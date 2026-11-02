"""New tenant onboarding survives a fresh API process in S3 mode."""

import time
import json

import boto3
from fastapi.testclient import TestClient
from moto import mock_aws

from src.api.app import app
from src.api.auth import TENANT_AUTH_MAPPING, TENANT_KEY_RECORDS, get_key_record, load_tenant_auth
from src.api.recommendations import clear_model_cache
from src.api.onboarding import recover_interrupted_training
from src.utils.config import clear_tenant_config_cache, load_config
from src.utils.key_manager import regenerate_tenant_keys


def test_s3_onboarding_from_upload_through_recommendation(monkeypatch):
    monkeypatch.setenv("STORAGE_BACKEND", "s3")
    monkeypatch.setenv("STORAGE_S3_BUCKET", "ai-pod-onboarding-test")
    monkeypatch.setenv("AWS_DEFAULT_REGION", "us-east-1")
    monkeypatch.setenv("AI_POD_ENV", "development")
    monkeypatch.setattr("src.api.rate_limiter.get_tenant_rate_limit", lambda t, scope="onboarding": 40)
    tenant = "aws_onboarding_test"
    key = "sk-aws-onboarding-test-secret"
    TENANT_AUTH_MAPPING[key] = tenant
    TENANT_KEY_RECORDS[key] = {"tenant_id": tenant, "key_type": "private"}
    sample_csv = (
        "user_id,account_age,subscription_tier,cloud_storage,security_backup\n"
        "u1,12,Pro,Yes,No\n"
        "u2,24,Enterprise,Yes,Yes\n"
        "u3,6,Basic,No,No\n"
        "u4,36,Enterprise,Yes,Yes\n"
        "u5,18,Pro,No,Yes\n"
    )
    try:
        with mock_aws():
            s3 = boto3.client("s3", region_name="us-east-1")
            s3.create_bucket(Bucket="ai-pod-onboarding-test")
            boto3.client("ssm", region_name="us-east-1").put_parameter(
                Name="/ai_pod/tenants_auth", Type="SecureString",
                Value=json.dumps({"tenants_auth": {key: {"tenant_id": tenant, "key_type": "private"}}}),
            )
            with TestClient(app) as client:
                headers = {"X-API-Key": key}
                assert client.get("/v1/onboard/keys").status_code == 404
                assert client.post("/v1/onboard/issue-keys", json={"tenant_id": "intruder"}).status_code == 404
                upload = client.post("/v1/onboard/upload", json={"csv_content": sample_csv}, headers=headers)
                assert upload.status_code == 200, upload.text
                assert s3.get_object(Bucket="ai-pod-onboarding-test", Key=f"data/raw/{tenant}_raw.csv")["Body"].read()

                validation = client.post("/v1/onboard/validate", headers=headers)
                assert validation.status_code == 200, validation.text
                forbidden = client.post(
                    "/v1/onboard/validate",
                    json={"data_file": "data/raw/another_company_raw.csv"}, headers=headers,
                )
                assert forbidden.status_code == 403
                config = validation.json()["candidate_config"]
                # A tenant cannot direct training to another tenant's dataset.
                config["data_source"]["path"] = "data/raw/another_company_raw.csv"
                confirm = client.post("/v1/onboard/confirm", json={"candidate_config": config}, headers=headers)
                assert confirm.status_code == 200, confirm.text
                saved = s3.get_object(Bucket="ai-pod-onboarding-test", Key=f"config/tenants/{tenant}.yaml")["Body"].read()
                assert f"data/raw/{tenant}_raw.csv".encode() in saved

                clear_tenant_config_cache()
                assert tenant in load_config()["tenants"]
                assert client.get("/v1/onboard/status", headers=headers).json()["status"] == "ready_to_train"
                train = client.post("/v1/onboard/train", headers=headers)
                assert train.status_code == 202, train.text
                deadline = time.monotonic() + 25
                while time.monotonic() < deadline:
                    status = client.get("/v1/onboard/status", headers=headers).json()
                    if status["status"] in {"complete", "failed"}:
                        break
                    time.sleep(0.1)
                assert status["status"] == "complete", status

                clear_model_cache()
                clear_tenant_config_cache()
                response = client.get("/v1/recommendations?customer_id=u1&top_n=2", headers=headers)
                assert response.status_code == 200, response.text
                assert response.json()["tenant_id"] == tenant
                assert response.json()["recommendations"]
    finally:
        TENANT_AUTH_MAPPING.pop(key, None)
        TENANT_KEY_RECORDS.pop(key, None)
        clear_tenant_config_cache()
        clear_model_cache()


def test_interrupted_s3_training_is_recovered_on_startup(monkeypatch):
    monkeypatch.setenv("STORAGE_BACKEND", "s3")
    monkeypatch.setenv("STORAGE_S3_BUCKET", "ai-pod-recovery-test")
    monkeypatch.setenv("AWS_DEFAULT_REGION", "us-east-1")
    started = []
    monkeypatch.setattr("src.api.onboarding._start_background_training", lambda tenant, config: started.append(tenant))
    try:
        with mock_aws():
            s3 = boto3.client("s3", region_name="us-east-1")
            s3.create_bucket(Bucket="ai-pod-recovery-test")
            s3.put_object(Bucket="ai-pod-recovery-test", Key="config/tenants/recovery_tenant.yaml", Body=b"data_source: {type: csv, path: data/raw/recovery_tenant_raw.csv}\n")
            s3.put_object(Bucket="ai-pod-recovery-test", Key="status/recovery_tenant.json", Body=b'{"status":"queued"}')
            clear_tenant_config_cache()
            recover_interrupted_training()
            assert started == ["recovery_tenant"]
    finally:
        clear_tenant_config_cache()


def test_rotated_key_on_another_replica_keeps_tenant_and_rejects_old_key(monkeypatch):
    monkeypatch.setenv("STORAGE_BACKEND", "s3")
    monkeypatch.setenv("STORAGE_S3_BUCKET", "ai-pod-rotation-test")
    monkeypatch.setenv("AWS_DEFAULT_REGION", "us-east-1")
    old_key = "sk-acme-old-secret"
    try:
        with mock_aws():
            boto3.client("s3", region_name="us-east-1").create_bucket(Bucket="ai-pod-rotation-test")
            boto3.client("ssm", region_name="us-east-1").put_parameter(
                Name="/ai_pod/tenants_auth", Type="SecureString",
                Value=json.dumps({"tenants_auth": {old_key: {"tenant_id": "acme", "key_type": "private"}}}),
            )
            clear_tenant_config_cache()
            load_tenant_auth()
            assert get_key_record(old_key)["tenant_id"] == "acme"
            new_keys = regenerate_tenant_keys("acme")
            assert new_keys["sk"] != old_key
            assert new_keys["private_key"]["key_type"] == "private"
            # Simulate a second API process that still has the old key cached.
            TENANT_KEY_RECORDS[old_key] = {"tenant_id": "acme", "key_type": "private"}
            TENANT_AUTH_MAPPING[old_key] = "acme"
            monkeypatch.setattr("src.api.auth._AUTH_LAST_REFRESH", time.monotonic() - 20)
            assert get_key_record(old_key) is None
            assert get_key_record(new_keys["sk"])["tenant_id"] == "acme"
    finally:
        TENANT_KEY_RECORDS.pop(old_key, None)
        TENANT_AUTH_MAPPING.pop(old_key, None)
        clear_tenant_config_cache()
