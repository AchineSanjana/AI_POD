-- Apply once to an existing billing database before offering Advanced/Scale.
ALTER TABLE paddle_checkout_intents
    DROP CONSTRAINT IF EXISTS paddle_checkout_intents_plan_code_check;
ALTER TABLE paddle_checkout_intents
    ADD CONSTRAINT paddle_checkout_intents_plan_code_check
    CHECK (plan_code IN ('starter', 'growth', 'scale'));
