(() => {
  'use strict';

  const $ = (id) => document.getElementById(id);
  const accountSessionKey = 'aipod-account-session';
  const state = { token: null, account: null, email: null, businesses: [], activeBusiness: null, privateKey: null, usage: null, candidateConfig: null, paddleCatalog: null, paddlePrices: {}, paddleToken: null, enterpriseQuote: null, enterprisePrice: null };
  const activeTenant = () => state.activeBusiness?.tenant_id || state.account?.tenant_id;
  const activePublicKey = () => state.activeBusiness?.public_key || null;
  let toastTimer;
  let trainingTimer;

  function toast(message) {
    const node = $('toast');
    node.textContent = message;
    node.hidden = false;
    clearTimeout(toastTimer);
    toastTimer = setTimeout(() => { node.hidden = true; }, 4200);
  }

  function errorText(error) {
    const detail = error && error.detail;
    if (typeof detail === 'string') return detail;
    if (Array.isArray(detail)) return detail.map((item) => item.msg || 'Check the form').join('. ');
    return 'Something went wrong. Please try again.';
  }

  async function request(path, options = {}) {
    const headers = new Headers(options.headers || {});
    if (state.token && !headers.has('Authorization')) headers.set('Authorization', `Bearer ${state.token}`);
    let response;
    try {
      response = await fetch(path, { ...options, headers, cache: 'no-store' });
    } catch {
      throw new Error('Cannot reach the AI-POD API. Check your connection and try again.');
    }
    const payload = await response.json().catch(() => ({}));
    if (!response.ok) {
      const error = new Error(errorText(payload));
      error.status = response.status;
      throw error;
    }
    return payload;
  }

  function setTab(name) {
    const login = name === 'login';
    $('loginTab').setAttribute('aria-selected', String(login));
    $('signupTab').setAttribute('aria-selected', String(!login));
    $('loginPanel').hidden = !login;
    $('signupPanel').hidden = login;
    $('authTitle').textContent = login ? 'Welcome to your workspace' : 'Create your company workspace';
    (login ? $('loginEmail') : $('signupCompany')).focus();
  }

  function setBusy(button, busy, label) {
    button.disabled = busy;
    button.setAttribute('aria-busy', String(busy));
    button.textContent = busy ? 'Please wait…' : label;
  }

  function setFormError(id, message) {
    const node = $(id);
    node.textContent = message || '';
    node.hidden = !message;
  }

  function updateOverviewActions() {
    const needsPlan = !state.account?.public_key;
    $('noticeText').textContent = needsPlan
      ? 'Your workspace is ready. Choose a plan to activate API access, then connect your data.'
      : 'Your workspace is ready. Continue setup to connect your data and recommendations.';
    for (const id of ['overviewPrimaryAction', 'overviewGuideAction']) {
      const action = $(id);
      action.dataset.view = needsPlan ? 'usage' : 'setup';
      action.textContent = needsPlan ? 'Choose a plan →' : id === 'overviewGuideAction' ? 'Open setup guide →' : 'Continue setup →';
    }
  }

  async function openWorkspace(token, email) {
    state.token = token;
    state.email = email;
    try {
      state.account = await request('/v1/accounts/me');
      await loadBusinesses();
    } catch (error) {
      state.token = null;
      sessionStorage.removeItem(accountSessionKey);
      throw error;
    }
    sessionStorage.setItem(accountSessionKey, JSON.stringify({ token, email }));
    $('authScreen').hidden = true;
    $('appScreen').hidden = false;
    $('skipLink').setAttribute('href', '#appMain');
    $('companyPill').textContent = state.account.company_name;
    $('welcomeName').textContent = state.account.company_name;
    $('settingsCompany').textContent = state.account.company_name;
    renderActiveBusiness();
    $('activateTrial').hidden = true;
    $('trialActivationStatus').textContent = state.account.public_key
      ? 'This workspace already has API keys' : 'Choose a trial to receive API keys';
    updateOverviewActions();
    renderExamples();
    const requestedView = location.hash.slice(1);
    showView(viewLabels[requestedView] ? requestedView : 'overview');
    loadUsage();
    loadTrialAvailability();
    if (sessionStorage.getItem('aipod-paddle-pending')) {
      showView('usage');
      $('checkoutStatus').textContent = 'Checking Paddle’s server payment notification…';
      checkPayment();
    }
  }

  async function authenticate(email, password) {
    const login = await request('/v1/accounts/login', {
      method: 'POST', headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ email, password })
    });
    await openWorkspace(login.access_token, email);
  }

  function restoreAccountSession() {
    let saved;
    try { saved = JSON.parse(sessionStorage.getItem(accountSessionKey) || 'null'); }
    catch { sessionStorage.removeItem(accountSessionKey); }
    if (!saved?.token || !saved?.email) return;
    openWorkspace(saved.token, saved.email).catch(() => {
      sessionStorage.removeItem(accountSessionKey);
      setTab('login');
    });
  }

  async function loadTrialAvailability() {
    if (!state.account || state.account.public_key) return;
    try {
      const availability = await request('/v1/accounts/trial/availability');
      $('activateTrial').hidden = !availability.available;
      $('trialActivationStatus').textContent = availability.available
        ? 'No card required. Trial time starts when you activate.'
        : availability.email_verification_required
          ? 'Verify your company email before activating a trial.'
          : 'Activation requires the billing service';
    } catch {
      $('activateTrial').hidden = true;
      $('trialActivationStatus').textContent = 'Trial activation is unavailable right now.';
    }
  }

  async function handleLogin(event) {
    event.preventDefault();
    const form = $('loginPanel');
    if (!form.reportValidity()) return;
    setFormError('loginError', '');
    const button = $('loginSubmit');
    setBusy(button, true, 'Sign in →');
    try {
      await authenticate($('loginEmail').value.trim(), $('loginPassword').value);
      $('loginPassword').value = '';
      toast('Signed in to your company workspace.');
    } catch (error) {
      setFormError('loginError', error.message);
    } finally {
      setBusy(button, false, 'Sign in →');
    }
  }

  async function handleSignup(event) {
    event.preventDefault();
    const form = $('signupPanel');
    if (!form.reportValidity()) return;
    setFormError('signupError', '');
    const button = $('signupSubmit');
    const email = $('signupEmail').value.trim();
    const password = $('signupPassword').value;
    setBusy(button, true, 'Create workspace →');
    try {
      const created = await request('/v1/accounts/signup', {
        method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ company_name: $('signupCompany').value.trim(), email, password })
      });
      if (created.private_key) {
        state.privateKey = created.private_key;
        showKeyDialog(created.private_key, created.public_key);
      }
      $('signupPassword').value = '';
      try {
        await authenticate(email, password);
        if (!created.private_key) {
          showView('overview');
          toast('Workspace created. Choose a plan to activate API access.');
        }
      } catch (error) {
        setFormError('signupError', `Workspace created. Sign in to choose a package. ${error.message}`);
      }
    } catch (error) {
      setFormError('signupError', error.message);
    } finally {
      setBusy(button, false, 'Create workspace →');
    }
  }

  function showKeyDialog(privateKey, publicKey) {
    $('newPrivateKey').value = privateKey || '';
    $('newPublicKey').value = publicKey || '';
    $('newPrivateKey').closest('.key-display').hidden = !privateKey;
    $('newPublicKey').closest('.key-display').hidden = !publicKey;
    document.querySelector('label[for="newPrivateKey"]').hidden = !privateKey;
    document.querySelector('label[for="newPublicKey"]').hidden = !publicKey;
    $('keyDialogTitle').textContent = privateKey ? 'Save your private key now.' : 'Copy your public key now.';
    $('keyDialog').querySelector('p').textContent = privateKey
      ? 'This is the only time it will be shown in the portal. Store it in a secure password manager or secret store before closing this window.'
      : 'Copy this key for your website. You can also find the current public key in Integration.';
    $('keyDialogDone').textContent = privateKey ? 'I have saved my private key' : 'Done';
    $('keyDialog').showModal();
    const input = privateKey ? $('newPrivateKey') : $('newPublicKey');
    input.focus();
    input.select();
  }

  function closeKeyDialog() {
    $('keyDialog').close();
    $('newPrivateKey').value = '';
    $('newPublicKey').value = '';
    if (state.account) showView('businesses');
  }

  function signOut() {
    state.token = null;
    state.account = null;
    state.email = null;
    state.businesses = [];
    state.activeBusiness = null;
    state.privateKey = null;
    state.usage = null;
    state.candidateConfig = null;
    state.paddleCatalog = null;
    state.paddlePrices = {};
    sessionStorage.removeItem(accountSessionKey);
    sessionStorage.removeItem('aipod-paddle-pending');
    clearTimeout(trainingTimer);
    $('privateKeyInput').value = '';
    $('newPrivateKey').value = '';
    $('newPublicKey').value = '';
    $('appScreen').hidden = true;
    $('authScreen').hidden = false;
    $('skipLink').setAttribute('href', '#main');
    setTab('login');
    toast('Signed out. Your session keys were cleared from this browser.');
  }

  const viewLabels = { overview: 'Overview', setup: 'Get started', integration: 'Integration', businesses: 'Businesses & keys', usage: 'Usage & plan', settings: 'Settings' };
  function showView(name) {
    if (!state.account || !viewLabels[name]) return;
    for (const view of Object.keys(viewLabels)) $('view-' + view).hidden = view !== name;
    document.querySelectorAll('[data-view]').forEach((button) => {
      const active = button.dataset.view === name;
      button.classList.toggle('active', active);
      if (active && button.classList.contains('nav-item')) button.setAttribute('aria-current', 'page');
      else button.removeAttribute('aria-current');
    });
    $('currentViewLabel').textContent = viewLabels[name];
    history.replaceState(null, '', name === 'overview' ? '/portal' : `/portal#${name}`);
    if (name === 'usage') { loadUsage(); loadPaddleCatalog(); }
    if (name === 'businesses') loadKeys();
    window.scrollTo({ top: 0, behavior: 'instant' });
  }

  function renderExamples() {
    if (!state.account) return;
    const key = activePublicKey();
    const origin = window.location.origin;
    $('apiExample').textContent = `# Install once: pip install requests
import os
import requests

AI_POD_URL = "${origin}"
PRIVATE_KEY = os.environ["AI_POD_PRIVATE_KEY"]

def get_recommendations(customer_id):
    response = requests.get(
        f"{AI_POD_URL}/v1/recommendations",
        headers={"X-API-Key": PRIVATE_KEY},
        params={"customer_id": customer_id, "top_n": 5},
        timeout=10,
    )
    response.raise_for_status()
    return response.json()["recommendations"]

# Call on your server with a customer ID from your dataset:
items = get_recommendations("YOUR_CUSTOMER_ID")`;
    if (!key) {
      $('sdkExample').textContent = 'Activate a package to receive a public key for this business.';
      return;
    }
    $('sdkExample').textContent = `<div id="ai-pod-recommendations"></div>
<script src="${origin}/sdk.js" data-tenant-key="${key}"></script>
<script>
  // Use the same customer ID that appears in your training data.
  AIPod.identify("YOUR_CUSTOMER_ID");
  AIPod.getRecommendations().then((items) => {
    AIPod.renderWidget("ai-pod-recommendations", items);
  });
  // On a product page, send the product ID from your catalog:
  // AIPod.track("view", "YOUR_PRODUCT_ID");
</script>`;
  }

  async function loadBusinesses() {
    const data = await request('/v1/accounts/businesses');
    state.businesses = data.businesses || [];
    const selected = state.activeBusiness?.tenant_id || state.account.tenant_id;
    state.activeBusiness = state.businesses.find((business) => business.tenant_id === selected) || state.businesses[0];
    const select = $('businessSelect');
    select.replaceChildren();
    for (const business of state.businesses) {
      const option = new Option(business.name, business.tenant_id);
      select.add(option);
    }
    select.value = activeTenant();
    renderBusinessList();
    renderActiveBusiness();
  }

  function renderBusinessList() {
    const list = $('businessList');
    list.replaceChildren();
    for (const business of state.businesses) {
      const row = document.createElement('div');
      row.className = 'business-row';
      const title = document.createElement('strong');
      title.textContent = business.name;
      const id = document.createElement('code');
      id.textContent = business.tenant_id;
      const button = document.createElement('button');
      button.type = 'button';
      button.className = 'copy-button';
      button.textContent = business.tenant_id === activeTenant() ? 'Selected' : 'Select';
      button.disabled = business.tenant_id === activeTenant();
      button.addEventListener('click', () => selectBusiness(business.tenant_id));
      row.append(title, id, button);
      list.append(row);
    }
  }

  function renderActiveBusiness() {
    if (!state.activeBusiness) return;
    $('businessSelect').value = activeTenant();
    $('overviewTenant').textContent = activeTenant();
    $('settingsTenant').textContent = activeTenant();
    $('settingsPublicKey').textContent = activePublicKey() || 'Create a public key';
    $('publicKeyDisplay').textContent = activePublicKey() || 'Create a public key';
    $('keyBusinessTitle').textContent = `${state.activeBusiness.name} keys`;
    renderBusinessList();
    renderExamples();
  }

  function selectBusiness(tenantId) {
    const business = state.businesses.find((item) => item.tenant_id === tenantId);
    if (!business) return;
    state.activeBusiness = business;
    state.privateKey = null;
    state.candidateConfig = null;
    $('privateKeyInput').value = '';
    $('keyStatus').textContent = 'Enter a private key for the selected business.';
    $('modelSummary').textContent = 'Connect your API key';
    $('modelDetail').textContent = 'Enter a private key for this business to check its model.';
    renderActiveBusiness();
    loadKeys();
  }

  async function createBusiness(event) {
    event.preventDefault();
    const button = event.currentTarget.querySelector('button[type="submit"]');
    if (button.disabled) return;
    setBusy(button, true, 'Create');
    const status = $('businessStatus');
    status.textContent = 'Creating business…';
    try {
      const business = await request('/v1/accounts/businesses', {
        method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ name: $('businessName').value.trim() })
      });
      $('businessName').value = '';
      await loadBusinesses();
      selectBusiness(business.tenant_id);
      status.textContent = 'Business created. Its data and model are separate. Create keys to integrate it.';
    } catch (error) { status.textContent = error.message; }
    finally { setBusy(button, false, 'Create'); }
  }

  async function loadKeys() {
    if (!state.activeBusiness) return;
    const list = $('businessKeyList');
    list.textContent = 'Loading keys…';
    const tenantId = activeTenant();
    try {
      const data = await request(`/v1/accounts/businesses/${encodeURIComponent(tenantId)}/keys`);
      if (tenantId !== activeTenant()) return;
      list.replaceChildren();
      if (!data.keys.length) { list.textContent = 'No keys for this business yet.'; return; }
      for (const key of data.keys) {
        const row = document.createElement('div');
        row.className = 'business-row';
        const title = document.createElement('strong');
        title.textContent = `${key.label} · ${key.key_type}`;
        const prefix = document.createElement('code');
        prefix.textContent = key.prefix;
        const button = document.createElement('button');
        button.type = 'button';
        button.className = 'copy-button';
        button.textContent = 'Revoke';
        button.addEventListener('click', () => revokeKey(tenantId, key.key_id));
        row.append(title, prefix, button);
        list.append(row);
      }
    } catch (error) { list.textContent = error.message; }
  }

  async function createKey(event) {
    event.preventDefault();
    const button = event.currentTarget.querySelector('button[type="submit"]');
    if (button.disabled) return;
    setBusy(button, true, 'Create API key');
    const status = $('keyCreateStatus');
    const tenantId = activeTenant();
    status.textContent = 'Creating key…';
    try {
      const key = await request(`/v1/accounts/businesses/${encodeURIComponent(tenantId)}/keys`, {
        method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ label: $('keyLabel').value.trim(), key_type: $('keyType').value })
      });
      $('keyLabel').value = '';
      if (key.key_type === 'private') state.privateKey = key.key;
      await loadBusinesses();
      showKeyDialog(key.key_type === 'private' ? key.key : null, key.key_type === 'public' ? key.key : null);
      status.textContent = 'Key created. Copy it now; secret keys are shown only once.';
      loadKeys();
    } catch (error) { status.textContent = error.message; }
    finally { setBusy(button, false, 'Create API key'); }
  }

  async function revokeKey(tenantId, keyId) {
    if (!confirm('Revoke this key? Requests using it will stop after the key registry refresh.')) return;
    try {
      await request(`/v1/accounts/businesses/${encodeURIComponent(tenantId)}/keys/${encodeURIComponent(keyId)}`, { method: 'DELETE' });
      state.privateKey = null;
      await loadBusinesses();
      loadKeys();
      toast('Key revoked. Other keys remain active.');
    } catch (error) { toast(error.message); }
  }

  function number(value) { return Number(value || 0).toLocaleString(); }
  function percentage(used, limit) { return limit > 0 ? `${Math.min(100, Math.max(0, used / limit * 100))}%` : '0%'; }
  async function loadUsage() {
    if (!state.token) return;
    try {
      const snapshot = await request('/v1/accounts/billing/usage');
      if (!state.account || snapshot.tenant_id !== state.account.tenant_id) throw new Error('Usage tenant mismatch');
      state.usage = snapshot;
      $('usageEmpty').hidden = true;
      $('usageContent').hidden = false;
      $('usagePlan').textContent = snapshot.plan_code || 'Unassigned';
      $('usageStatus').textContent = snapshot.status || 'Unknown';
      $('usagePeriod').textContent = `${snapshot.period_start || '—'} to ${snapshot.period_end || '—'} (UTC)`;
      const usage = snapshot.usage || {};
      const personalized = Number(usage.recommendation_personalized || 0);
      const events = Number(usage.tracked_event || 0);
      const personalizedLimit = Number(snapshot.included_personalized || 0);
      const eventLimit = Number(snapshot.included_events || 0);
      $('usagePersonalized').textContent = number(personalized);
      $('usagePersonalizedLimit').textContent = `${number(personalizedLimit)} included for this period`;
      $('personalizedMeter').style.width = percentage(personalized, personalizedLimit);
      $('usageEvents').textContent = number(events);
      $('usageEventsLimit').textContent = `${number(eventLimit)} accepted events included`;
      $('eventsMeter').style.width = percentage(events, eventLimit);
      $('usageFreshness').textContent = snapshot.stale ? 'Showing the last verified usage snapshot. A refresh is pending.' : 'Observed counts may lag while events are processed.';
      $('recommendationSummary').textContent = number(personalized);
      $('planSummary').textContent = snapshot.plan_code || 'Unassigned';
      $('planSummarySub').textContent = snapshot.status || 'Status unavailable';
    } catch {
      state.usage = null;
      $('usageContent').hidden = true;
      $('usageEmpty').hidden = false;
      $('recommendationSummary').textContent = '—';
      $('planSummary').textContent = 'Not available';
      $('planSummarySub').textContent = 'Billing service is not connected';
    }
  }

  async function loadModelStatus() {
    if (!state.privateKey) {
      $('modelDetail').textContent = 'Enter your private API key above to load your tenant’s status.';
      $('modelSummary').textContent = 'Connect your API key';
      return false;
    }
    $('modelDetail').textContent = 'Checking your model status…';
    try {
      const result = await request('/v1/onboard/status', { headers: { 'X-API-Key': state.privateKey } });
      if (result.tenant_id !== activeTenant()) throw new Error('This key belongs to a different business.');
      const status = result.status || (result.has_model ? 'ready' : 'not trained');
      $('modelSummary').textContent = result.has_model ? 'Ready to serve' : status.replaceAll('_', ' ');
      $('modelSummarySub').textContent = 'Status from your tenant model';
      $('modelDetail').textContent = result.message || `Current status: ${status}.`;
      $('keyStatus').textContent = 'Private key accepted for this browser session.';
      if (status === 'queued' || status === 'running') {
        clearTimeout(trainingTimer);
        trainingTimer = setTimeout(loadModelStatus, 6000);
      }
      return true;
    } catch (error) {
      $('modelDetail').textContent = error.message;
      $('keyStatus').textContent = 'Could not verify this private key.';
      return false;
    }
  }

  async function usePrivateKey() {
    const candidate = $('privateKeyInput').value.trim();
    if (!candidate.startsWith('sk-')) {
      $('keyStatus').textContent = 'Enter a private API key beginning with sk-.';
      return;
    }
    state.privateKey = candidate;
    $('privateKeyInput').value = '';
    if (!(await loadModelStatus())) state.privateKey = null;
  }

  function setUploadStatus(message) { $('uploadStatus').textContent = message; }

  async function uploadDataset() {
    if (!state.privateKey) {
      setUploadStatus('Enter and verify your private API key first.');
      return;
    }
    const file = $('datasetFile').files[0];
    if (!file) { setUploadStatus('Choose a CSV file first.'); return; }
    if (file.size > 10 * 1024 * 1024) { setUploadStatus('Choose a CSV file smaller than 10 MB.'); return; }
    const button = $('uploadDataset');
    setBusy(button, true, 'Upload & inspect');
    $('datasetReview').hidden = true;
    state.candidateConfig = null;
    try {
      setUploadStatus('Uploading your dataset…');
      const uploaded = await request('/v1/onboard/upload', {
        method: 'POST', headers: { 'X-API-Key': state.privateKey, 'Content-Type': 'text/csv' }, body: file
      });
      if (uploaded.tenant_id !== activeTenant()) throw new Error('Dataset tenant mismatch.');
      setUploadStatus(`Uploaded ${number(uploaded.rows)} rows. Inspecting fields…`);
      const review = await request('/v1/onboard/validate', {
        method: 'POST', headers: { 'X-API-Key': state.privateKey, 'Content-Type': 'application/json' }, body: '{}'
      });
      if (review.tenant_id !== activeTenant()) throw new Error('Review tenant mismatch.');
      state.candidateConfig = review.candidate_config;
      $('datasetReviewTitle').textContent = `${number(uploaded.rows)} rows · ${number(uploaded.columns.length)} columns`;
      $('datasetReviewSummary').textContent = review.summary || 'Review the detected configuration before training.';
      const warnings = review.needs_review || [];
      $('datasetReviewWarnings').hidden = warnings.length === 0;
      $('datasetReviewWarnings').textContent = warnings.length
        ? `${warnings.length} field(s) need review: ${warnings.map((item) => item.name).join(', ')}. Open advanced onboarding to confirm their mapping.`
        : '';
      $('confirmDataset').disabled = warnings.length > 0;
      $('datasetReview').hidden = false;
      setUploadStatus(warnings.length ? 'Dataset uploaded. Review ambiguous fields before training.' : 'Dataset inspected. Confirm to train your model.');
    } catch (error) {
      setUploadStatus(error.message);
    } finally {
      setBusy(button, false, 'Upload & inspect');
    }
  }

  async function confirmAndTrain() {
    if (!state.privateKey || !state.candidateConfig) return;
    const button = $('confirmDataset');
    setBusy(button, true, 'Confirm mapping & train →');
    try {
      const confirmed = await request('/v1/onboard/confirm', {
        method: 'POST', headers: { 'X-API-Key': state.privateKey, 'Content-Type': 'application/json' },
        body: JSON.stringify({ candidate_config: state.candidateConfig })
      });
      if (!confirmed.config_saved) throw new Error('The dataset mapping was not saved.');
      const training = await request('/v1/onboard/train', {
        method: 'POST', headers: { 'X-API-Key': state.privateKey, 'Content-Type': 'application/json' },
        body: JSON.stringify({ run_pipeline: true })
      });
      setUploadStatus(training.message || 'Training has started.');
      $('datasetReview').hidden = true;
      state.candidateConfig = null;
      loadModelStatus();
    } catch (error) {
      setUploadStatus(error.message);
    } finally {
      setBusy(button, false, 'Confirm mapping & train →');
    }
  }

  async function activateTrial() {
    if (!state.account || state.account.public_key) return;
    const button = $('activateTrial');
    setBusy(button, true, 'Start free trial');
    try {
      const grant = await request('/v1/accounts/trial/activate', {
        method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ package_preference: 'starter' })
      });
      if (grant.tenant_id !== state.account.tenant_id) throw new Error('Trial tenant mismatch.');
      state.privateKey = grant.private_key;
      state.account.public_key = grant.public_key;
      updateOverviewActions();
      $('publicKeyDisplay').textContent = grant.public_key;
      $('settingsPublicKey').textContent = grant.public_key;
      $('trialActivationStatus').textContent = `Trial ends ${new Date(grant.trial_expires_at).toLocaleString()}`;
      button.hidden = true;
      renderExamples();
      showKeyDialog(grant.private_key, grant.public_key);
      loadUsage();
    } catch (error) {
      $('trialActivationStatus').textContent = error.message;
    } finally {
      setBusy(button, false, 'Start free trial');
    }
  }

  function renderPaddlePricing() {
    const container = $('paddlePricingCards');
    container.replaceChildren();
    if (!state.paddleCatalog) return;
    const interval = document.querySelector('input[name="billingInterval"]:checked').value;
    for (const tier of state.paddleCatalog.tiers) {
      const card = document.createElement('article');
      card.className = 'plan-card';
      const name = document.createElement('h3');
      name.textContent = tier.name;
      const description = document.createElement('p');
      description.textContent = tier.description;
      const price = document.createElement('strong');
      price.className = 'paddle-price';
      const priceId = tier.priceId[interval];
      price.textContent = state.paddlePrices[priceId] || 'Price unavailable';
      const frequency = document.createElement('span');
      frequency.className = 'plan-foot';
      frequency.textContent = interval === 'month' ? 'per month' : 'per year';
      const features = document.createElement('ul');
      for (const feature of tier.features) {
        const item = document.createElement('li');
        item.textContent = feature;
        features.append(item);
      }
      const button = document.createElement('button');
      button.type = 'button';
      button.className = 'button button-primary';
      button.dataset.checkoutPlan = tier.code;
      button.textContent = `Subscribe to ${tier.name}`;
      button.disabled = !state.paddlePrices[priceId];
      card.append(name, description, price, frequency, features, button);
      container.append(card);
    }
  }

  async function loadEnterpriseQuote() {
    if (!state.token) return;
    state.enterprisePrice = null;
    $('enterpriseOffer').hidden = true;
    $('enterpriseCheckoutButton').disabled = true;
    try {
      const quote = await request('/v1/accounts/enterprise/quote');
      state.enterpriseQuote = quote;
      $('enterpriseStatus').dataset.state = quote.status;
      $('enterpriseRequestForm').hidden = ['requested', 'offered', 'accepted'].includes(quote.status);
      if (quote.status === 'none') {
        $('enterpriseStatus').textContent = 'Request a quote to agree on your price and capacity.';
        return;
      }
      if (quote.status === 'requested') {
        $('enterpriseStatus').textContent = 'Your request is saved. An operator must review it and prepare a private quote.';
        return;
      }
      if (quote.status === 'expired') {
        $('enterpriseStatus').textContent = 'This quote expired. Contact the team for a new offer.';
        return;
      }
      if (quote.status === 'accepted') {
        $('enterpriseStatus').textContent = 'Your Enterprise quote was accepted. Check your current package above.';
        return;
      }
      if (quote.status !== 'offered' || !/^pri_[a-z0-9]{26}$/.test(quote.price_id)) {
        throw new Error('Enterprise quote is incomplete.');
      }
      $('enterpriseOffer').hidden = false;
      $('enterpriseOfferFrequency').textContent = quote.interval === 'year' ? 'per year' : 'per month';
      $('enterpriseOfferPersonalized').textContent = number(quote.included_personalized);
      $('enterpriseOfferEvents').textContent = number(quote.included_events);
      $('enterpriseOfferRpm').textContent = number(quote.rate_limit_rpm) + ' / minute';
      $('enterpriseOfferTerms').textContent = 'Allowances apply to each quoted billing period. Quote valid until ' + new Date(quote.expires_at).toLocaleDateString() + '. Final tax details appear in Paddle checkout.';
      $('enterpriseCheckoutButton').hidden = Boolean(quote.requires_operator_upgrade);
      if (!state.paddleToken) {
        $('enterpriseOfferPrice').textContent = 'Price unavailable';
        $('enterpriseStatus').textContent = 'Paddle checkout must load before you can review this quote.';
        return;
      }
      const params = { items: [{ priceId: quote.price_id, quantity: 1 }] };
      if (state.paddleCatalog?.country_code) params.address = { countryCode: state.paddleCatalog.country_code };
      const preview = await Paddle.PricePreview(params);
      const item = preview.data.details.lineItems.find((entry) => entry.price.id === quote.price_id);
      if (!item?.formattedTotals?.total) throw new Error('Paddle did not return the Enterprise total.');
      state.enterprisePrice = item.formattedTotals.total;
      $('enterpriseOfferPrice').textContent = state.enterprisePrice;
      $('enterpriseCheckoutButton').disabled = Boolean(quote.requires_operator_upgrade);
      $('enterpriseStatus').textContent = quote.requires_operator_upgrade
        ? 'Your account already has a subscription. Ask our team to apply this quote to it in Paddle; your package updates after the signed webhook.'
        : 'Review the exact Paddle total before accepting this private quote.';
    } catch (error) {
      state.enterpriseQuote = null;
      state.enterprisePrice = null;
      $('enterpriseRequestForm').hidden = false;
      $('enterpriseStatus').dataset.state = 'error';
      $('enterpriseStatus').textContent = error.message;
    }
  }

  async function submitEnterpriseRequest(event) {
    event.preventDefault();
    const form = $('enterpriseRequestForm');
    if (!form.reportValidity()) return;
    const button = $('enterpriseRequestButton');
    setBusy(button, true, 'Request Enterprise quote');
    try {
      const responses = $('enterpriseResponses').valueAsNumber;
      const events = $('enterpriseEvents').valueAsNumber;
      const rpm = $('enterprisePeakRpm').valueAsNumber;
      if (!Number.isSafeInteger(responses) || responses <= 5000000 ||
          !Number.isSafeInteger(events) || events <= 50000000 ||
          !Number.isSafeInteger(rpm) || rpm <= 3000) {
        throw new Error('Enter expected capacity above Advanced for all three measures.');
      }
      const integration = $('enterpriseIntegration').selectedOptions[0].textContent;
      const timeline = $('enterpriseTimeline').selectedOptions[0].textContent;
      const billing = $('enterpriseBillingPreference').selectedOptions[0].textContent;
      const notes = $('enterpriseRequirements').value.trim();
      const requirements = [
        'Expected personalized responses per month: ' + responses,
        'Expected accepted tracking events per month: ' + events,
        'Expected peak API requests per minute: ' + rpm,
        'Integration focus: ' + integration,
        'Target start: ' + timeline,
        'Billing preference: ' + billing,
        'Additional context: ' + (notes || 'None provided')
      ].join('\n');
      await request('/v1/accounts/enterprise/request', {
        method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ requirements })
      });
      form.reset();
      await loadEnterpriseQuote();
    } catch (error) {
      $('enterpriseStatus').dataset.state = 'error';
      $('enterpriseStatus').textContent = error.message;
    } finally { setBusy(button, false, 'Send Enterprise brief →'); }
  }

  async function startEnterpriseCheckout() {
    const quote = state.enterpriseQuote;
    if (!quote || quote.status !== 'offered' || !state.enterprisePrice) return;
    const button = $('enterpriseCheckoutButton');
    setBusy(button, true, 'Review Enterprise checkout');
    try {
      const checkout = await request('/v1/accounts/enterprise/checkout', {
        method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ request_id: quote.request_id })
      });
      if (checkout.environment !== 'sandbox' || checkout.price_id !== quote.price_id ||
          checkout.client_token !== state.paddleToken) {
        throw new Error('The Enterprise quote changed. Refresh before checkout.');
      }
      sessionStorage.setItem('aipod-paddle-pending', checkout.intent_id);
      Paddle.Checkout.open({
        items: [{ priceId: quote.price_id, quantity: 1 }],
        customData: { intent_id: checkout.intent_id },
        customer: { email: state.email },
        settings: { displayMode: 'overlay', variant: 'one-page', successUrl: window.location.origin + '/welcome' }
      });
      $('enterpriseStatus').textContent = 'Complete your Enterprise sandbox checkout in Paddle.';
    } catch (error) {
      sessionStorage.removeItem('aipod-paddle-pending');
      $('enterpriseStatus').textContent = error.message;
    } finally { setBusy(button, false, 'Review Enterprise checkout'); }
  }

  async function loadPaddleCatalog() {
    $('checkoutStatus').textContent = 'Loading localized sandbox prices…';
    try {
      const catalog = await request('/v1/accounts/paddle/catalog');
      if (catalog.environment !== 'sandbox' || !catalog.client_token?.startsWith('test_') ||
          !Array.isArray(catalog.tiers) || catalog.tiers.length !== 3 || !window.Paddle) {
        throw new Error('Paddle Sandbox catalog is incomplete. Configure the sandbox token and six price IDs.');
      }
      const items = catalog.tiers.flatMap((tier) => ['month', 'year'].map((interval) => ({
        priceId: tier.priceId[interval], quantity: 1
      })));
      if (items.some((item) => !/^pri_[a-z0-9]{26}$/.test(item.priceId))) {
        throw new Error('Paddle Sandbox price IDs are invalid.');
      }
      if (state.paddleToken !== catalog.client_token) {
        Paddle.Environment.set(catalog.environment);
        Paddle.Initialize({ token: catalog.client_token, eventCallback: (data) => {
          if (data.name === 'checkout.completed') {
            window.location.assign('/welcome');
          }
        }});
        state.paddleToken = catalog.client_token;
      }
      const params = { items };
      if (catalog.country_code) params.address = { countryCode: catalog.country_code };
      const preview = await Paddle.PricePreview(params);
      const prices = {};
      for (const item of preview.data.details.lineItems) {
        prices[item.price.id] = item.formattedTotals.total;
      }
      if (items.some((item) => !prices[item.priceId])) throw new Error('Paddle did not return every package price.');
      state.paddleCatalog = catalog;
      state.paddlePrices = prices;
      renderPaddlePricing();
      $('checkoutStatus').textContent = 'Sandbox prices shown for your location. Final tax details appear in checkout.';
      await loadEnterpriseQuote();
    } catch (error) {
      state.paddleCatalog = null;
      state.paddlePrices = {};
      renderPaddlePricing();
      $('checkoutStatus').textContent = error.message || 'Could not load Paddle prices.';
      await loadEnterpriseQuote();
    }
  }

  async function startPaddleCheckout(event) {
    const button = event.target.closest('button[data-checkout-plan]');
    if (!button || !state.paddleCatalog) return;
    const interval = document.querySelector('input[name="billingInterval"]:checked').value;
    const tier = state.paddleCatalog.tiers.find((entry) => entry.code === button.dataset.checkoutPlan);
    if (!tier) return;
    const shownPriceId = tier.priceId[interval];
    if (!state.paddlePrices[shownPriceId]) return;
    setBusy(button, true, `Subscribe to ${tier.name}`);
    $('checkoutStatus').textContent = 'Preparing secure checkout…';
    try {
      const checkout = await request('/v1/accounts/paddle/checkout', {
        method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ plan_code: tier.code, interval })
      });
      if (checkout.environment !== state.paddleCatalog.environment ||
          checkout.client_token !== state.paddleCatalog.client_token || checkout.price_id !== shownPriceId) {
        throw new Error('The checkout price changed. Refresh pricing and try again.');
      }
      sessionStorage.setItem('aipod-paddle-pending', checkout.intent_id);
      Paddle.Checkout.open({
        items: [{ priceId: shownPriceId, quantity: 1 }],
        customData: { intent_id: checkout.intent_id },
        customer: { email: state.email },
        settings: { displayMode: 'overlay', variant: 'one-page', successUrl: `${window.location.origin}/welcome` }
      });
      $('checkoutStatus').textContent = 'Complete the simulated payment in Paddle’s checkout.';
    } catch (error) {
      sessionStorage.removeItem('aipod-paddle-pending');
      $('checkoutStatus').textContent = error.message;
    } finally { setBusy(button, false, `Subscribe to ${tier.name}`); }
  }

  async function checkPayment() {
    const button = $('checkPayment');
    setBusy(button, true, 'Check payment status');
    try {
      const result = await request('/v1/accounts/paddle/activate', { method: 'POST' });
      sessionStorage.removeItem('aipod-paddle-pending');
      const accessState = result.status === 'trialing' ? 'trial started' : 'package active';
      $('checkoutStatus').textContent = `${result.plan_code} ${accessState}. ${result.keys_issued ? 'Save your new keys now.' : 'Your existing keys remain valid.'}`;
      if (result.keys_issued) {
        state.privateKey = result.private_key;
        state.account.public_key = result.public_key;
        updateOverviewActions();
        showKeyDialog(result.private_key, result.public_key);
      }
      await loadBusinesses();
      loadUsage();
    } catch (error) {
      $('checkoutStatus').textContent = error.status === 409
        ? 'Payment is not confirmed yet. Wait for Paddle’s verified webhook, then check again.'
        : error.message;
    } finally { setBusy(button, false, 'Check payment status'); }
  }

  async function openPaddlePortal() {
    const button = $('managePaddleSubscription');
    setBusy(button, true, 'Open Paddle customer portal');
    $('paddlePortalStatus').textContent = 'Creating your secure portal session…';
    try {
      const result = await request('/v1/accounts/paddle/portal-session', { method: 'POST' });
      const url = new URL(result.url);
      if (url.protocol !== 'https:' || !url.hostname.endsWith('.paddle.com')) {
        throw new Error('Paddle returned an invalid customer portal URL.');
      }
      window.location.assign(url.href);
    } catch (error) {
      $('paddlePortalStatus').textContent = error.status === 409
        ? 'This company has no Paddle subscription. Choose a plan and complete checkout with this account first.'
        : error.message;
      setBusy(button, false, 'Open Paddle customer portal');
    }
  }

  async function copyValue(kind) {
    const values = {
      tenant: activeTenant(),
      publicKey: activePublicKey(),
      newPrivateKey: $('newPrivateKey').value,
      newPublicKey: $('newPublicKey').value,
      apiExample: $('apiExample').textContent,
      sdkExample: $('sdkExample').textContent
    };
    const value = values[kind];
    if (!value) return;
    try { await navigator.clipboard.writeText(value); toast('Copied to clipboard.'); }
    catch { toast('Copy was blocked by your browser. Select and copy the text manually.'); }
  }

  $('loginTab').addEventListener('click', () => setTab('login'));
  document.querySelector('.sidebar-top .brand').addEventListener('click', (event) => {
    event.preventDefault();
    showView('overview');
  });
  $('signupTab').addEventListener('click', () => setTab('signup'));
  document.querySelector('[role="tablist"]').addEventListener('keydown', (event) => {
    if (!['ArrowLeft', 'ArrowRight', 'Home', 'End'].includes(event.key)) return;
    event.preventDefault();
    const next = event.key === 'Home' ? 'login' : event.key === 'End' ? 'signup'
      : $('loginTab').getAttribute('aria-selected') === 'true' ? 'signup' : 'login';
    setTab(next);
    $(next + 'Tab').focus();
  });
  $('loginPanel').addEventListener('submit', handleLogin);
  $('signupPanel').addEventListener('submit', handleSignup);
  $('signOut').addEventListener('click', signOut);
  $('usePrivateKey').addEventListener('click', usePrivateKey);
  $('uploadDataset').addEventListener('click', uploadDataset);
  $('confirmDataset').addEventListener('click', confirmAndTrain);
  $('privateKeyInput').addEventListener('keydown', (event) => { if (event.key === 'Enter') usePrivateKey(); });
  $('refreshModel').addEventListener('click', loadModelStatus);
  $('refreshUsage').addEventListener('click', loadUsage);
  $('businessSelect').addEventListener('change', () => selectBusiness($('businessSelect').value));
  $('businessForm').addEventListener('submit', createBusiness);
  $('keyForm').addEventListener('submit', createKey);
  $('activateTrial').addEventListener('click', activateTrial);
  $('paddlePricingCards').addEventListener('click', startPaddleCheckout);
  document.querySelectorAll('input[name="billingInterval"]').forEach((input) => input.addEventListener('change', renderPaddlePricing));
  $('checkPayment').addEventListener('click', checkPayment);
  $('managePaddleSubscription').addEventListener('click', openPaddlePortal);
  $('enterpriseRequestForm').addEventListener('submit', submitEnterpriseRequest);
  $('enterpriseCheckoutButton').addEventListener('click', startEnterpriseCheckout);
  $('keyDialogDone').addEventListener('click', closeKeyDialog);
  $('keyDialog').addEventListener('cancel', (event) => event.preventDefault());
  document.querySelectorAll('[data-view]').forEach((button) => button.addEventListener('click', () => showView(button.dataset.view)));
  document.querySelectorAll('[data-copy]').forEach((button) => button.addEventListener('click', () => copyValue(button.dataset.copy)));
  restoreAccountSession();
})();
