import { useCallback, useEffect, useState } from 'react';
import { initializePaddle } from '@paddle/paddle-js';
import { useSearchParams } from 'react-router-dom';
import { Check, CreditCard, RefreshCw, ShieldCheck } from 'lucide-react';
import { useAuth } from '../../context/AuthContext';
import { isPaddleScriptLoadError, paddleLoadErrorMessage } from '../../utils/paddleLoadError';
import {
  createBillingPortalSession,
  changeBillingPlan,
  getBillingCatalog,
  prepareBillingCheckout,
  previewBillingPlanChange,
} from '../../api/client';
import './Plans.css';

let paddlePromise;
let checkoutEventSink = () => {};

function getPaddle(catalog) {
  if (!paddlePromise) {
    paddlePromise = initializePaddle({
      environment: catalog.environment,
      token: catalog.client_token,
      eventCallback: (event) => checkoutEventSink(event),
    }).then((instance) => {
      if (!instance) throw new Error('Paddle Checkout could not initialize.');
      return instance;
    }).catch((error) => {
      paddlePromise = undefined;
      throw error;
    });
  }
  return paddlePromise;
}

const STATUS_LABELS = {
  active: 'Active subscription',
  trialing: 'Paddle trial active',
  past_due: 'Payment needs attention',
  suspended: 'Subscription inactive',
};

// Local Vite review when the private billing service is not running. These
// describe capacity only; the checkout page never invents a currency amount.
const LOCAL_PREVIEW_TIERS = [
  { code:'starter', name:'Starter', description:'For a first recommendation integration.',
    features:['7-day Paddle trial','100,000 personalized responses per period','1,000,000 accepted events per period','120 requests per minute'], priceId:{} },
  { code:'growth', name:'Pro', description:'For growing catalogs and traffic.',
    features:['7-day Paddle trial','1,000,000 personalized responses per period','10,000,000 accepted events per period','600 requests per minute'], priceId:{} },
  { code:'scale', name:'Advanced', description:'For larger integrations.',
    features:['7-day Paddle trial','5,000,000 personalized responses per period','50,000,000 accepted events per period','3,000 requests per minute'], priceId:{} },
];

export default function Plans() {
  const [searchParams] = useSearchParams();
  const chosenPlan = ['starter', 'growth', 'scale'].includes(searchParams.get('plan')) ? searchParams.get('plan') : null;
  const { user, refreshPlan } = useAuth();
  const [catalog, setCatalog] = useState(null);
  const [paddle, setPaddle] = useState(null);
  const [prices, setPrices] = useState({});
  const [interval, setInterval] = useState(searchParams.get('interval') === 'year' ? 'year' : 'month');
  const [subscription, setSubscription] = useState(null);
  const [loading, setLoading] = useState(true);
  const [busy, setBusy] = useState('');
  const [message, setMessage] = useState('');
  const [awaitingUpgrade, setAwaitingUpgrade] = useState('');
  const [retry, setRetry] = useState(0);
  const [scriptLoadFailed, setScriptLoadFailed] = useState(false);

  const refreshStatus = useCallback(async () => {
    try {
      const status = await refreshPlan();
      setSubscription(status);
      setAwaitingUpgrade((current) => `${status?.plan_code}:${status?.current_interval}` === current ? '' : current);
    } catch (error) {
      setMessage(error.message || 'Could not check your subscription.');
    }
  }, [refreshPlan]);

  useEffect(() => {
    let active = true;
    const handleEvent = (event) => {
      if (!active) return;
      if (event?.name === 'checkout.payment.failed') {
        setMessage('The test payment was declined. Try another sandbox card in Paddle Checkout.');
      } else if (event?.name === 'checkout.completed') {
        setMessage('Checkout completed. Waiting for Paddle to confirm your subscription.');
      } else if (event?.name === 'checkout.closed') {
        setMessage('Checkout closed. You can reopen the same plan without starting over.');
      } else if (event?.name === 'checkout.loaded') {
        setMessage('Paddle Checkout is ready. Enter the sandbox card details to continue.');
      } else if (event?.name === 'checkout.error' || event?.name === 'checkout.payment.error') {
        setMessage('Paddle Checkout could not continue. Please try again.');
      }
    };
    checkoutEventSink = handleEvent;

    async function load() {
      setLoading(true);
      setMessage('');
      setScriptLoadFailed(false);
      setPrices({});
      setPaddle(null);
      try {
        // Subscription status can be temporarily unavailable while billing starts.
        // It must not prevent the catalog and Paddle prices from loading.
        const nextCatalog = await getBillingCatalog();
        if (nextCatalog.environment !== 'sandbox' ||
            !nextCatalog.client_token?.startsWith('test_') ||
            !Array.isArray(nextCatalog.tiers) || nextCatalog.tiers.length !== 3) {
          throw new Error('The Paddle sandbox catalog is not configured correctly.');
        }
        const items = nextCatalog.tiers.flatMap((tier) =>
          ['month', 'year'].map((billingInterval) => ({
            priceId: tier.priceId[billingInterval], quantity: 1,
          })),
        );
        if (items.some((item) => !/^pri_[a-z0-9]{26}$/.test(item.priceId))) {
          throw new Error('A Paddle sandbox price is missing.');
        }
        if (active) setCatalog(nextCatalog);
        const instance = await getPaddle(nextCatalog);
        const previewRequest = { items };
        if (nextCatalog.country_code) {
          previewRequest.address = { countryCode: nextCatalog.country_code };
        }
        const preview = await instance.PricePreview(previewRequest);
        const displayed = Object.fromEntries(
          preview.data.details.lineItems.map((item) => [
            item.price.id,
            item.formattedTotals.total,
          ]),
        );
        if (items.some((item) => !displayed[item.priceId])) {
          throw new Error('Paddle did not return every plan price.');
        }
        if (active) {
          setPrices(displayed);
          setPaddle(instance);
        }
      } catch (error) {
        if (active && import.meta.env.DEV && error?.status === 503) {
          setCatalog({ tiers: LOCAL_PREVIEW_TIERS, previewOnly: true });
          setMessage('Paddle sandbox pricing is offline. Start the billing service, then retry.');
        } else if (active) {
          setScriptLoadFailed(isPaddleScriptLoadError(error));
          setMessage(paddleLoadErrorMessage(error));
        }
      } finally {
        if (active) setLoading(false);
      }
    }
    load();
    refreshPlan().then((status) => {
      if (!active) return;
      setSubscription(status);
      if (status?.current_interval) setInterval(status.current_interval);
    }).catch(() => {});
    return () => {
      active = false;
      if (checkoutEventSink === handleEvent) checkoutEventSink = () => {};
    };
  }, [refreshPlan, retry]);

  async function subscribe(tier) {
    const priceId = tier.priceId[interval];
    if (!paddle || !prices[priceId]) return;
    setBusy(tier.code);
    setMessage('Preparing Paddle sandbox checkout…');
    try {
      const intent = await prepareBillingCheckout(tier.code, interval);
      if (intent.environment !== 'sandbox' || intent.price_id !== priceId || !intent.intent_id || !/^txn_[a-z0-9]{26}$/.test(intent.transaction_id)) {
        throw new Error('The checkout price changed. Refresh the page and try again.');
      }
      paddle.Checkout.open({
        transactionId: intent.transaction_id,
        ...(user?.email ? { customer: { email: user.email } } : {}),
        settings: {
          displayMode: 'overlay',
          variant: 'one-page',
          successUrl: `${window.location.origin}/welcome`,
        },
      });
      setMessage('Opening Paddle Checkout…');
    } catch (error) {
      setMessage(error.message || 'Could not open Paddle Checkout.');
    } finally {
      setBusy('');
    }
  }

  async function changePlan(tier) {
    setBusy(tier.code);
    setMessage('Checking the Paddle sandbox plan change…');
    try {
      const preview = await previewBillingPlanChange(tier.code, interval);
      const effective = preview.effective_at ? new Date(preview.effective_at).toLocaleString() : null;
      const summary = preview.kind === 'upgrade'
        ? `Switch to ${tier.name} now? ${preview.charge_now ? `Paddle will charge ${preview.charge_now} now.` : 'Your trial continues with no charge today.'} ${preview.next_payment ? `Next payment preview: ${preview.next_payment}.` : ''}`
        : preview.kind === 'interval_change'
        ? `Switch ${tier.name} to ${interval === 'year' ? 'yearly' : 'monthly'} billing now? ${preview.charge_now ? `Paddle will charge ${preview.charge_now} now.` : 'Paddle shows no immediate charge.'} ${preview.next_payment ? `Next payment preview: ${preview.next_payment}.` : ''}`
        : `Schedule ${tier.name} for ${effective}? Your current plan stays active until then. No charge today.${preview.next_payment ? ` Next payment preview: ${preview.next_payment}.` : ''}`;
      if (!window.confirm(summary)) {
        setMessage('No plan change made.');
        return;
      }
      const result = await changeBillingPlan(tier.code, interval);
      if (result.kind === 'upgrade' || result.kind === 'interval_change') {
        setAwaitingUpgrade(`${tier.code}:${interval}`);
        setMessage(`Paddle accepted the ${tier.name} ${interval === 'year' ? 'yearly' : 'monthly'} change. Waiting for the verified subscription update.`);
      } else {
        setMessage(`${tier.name} is scheduled for ${new Date(result.effective_at).toLocaleString()}. Your current access continues until then.`);
      }
      await refreshStatus();
    } catch (error) {
      setMessage(error.message || 'Could not change the Paddle plan.');
    } finally {
      setBusy('');
    }
  }

  async function manageSubscription(action = 'overview') {
    setBusy('portal');
    setMessage('Opening Paddle customer portal…');
    try {
      const { url } = await createBillingPortalSession(action);
      const parsed = new URL(url);
      if (parsed.protocol !== 'https:' || !parsed.hostname.endsWith('.paddle.com')) {
        throw new Error('Paddle returned an invalid portal address.');
      }
      window.location.assign(url);
    } catch (error) {
      setMessage(error.message || 'Could not open the customer portal.');
      setBusy('');
    }
  }

  const hasPlan = subscription?.plan_code !== 'trial' &&
    ['active', 'trialing', 'past_due'].includes(subscription?.status);
  const activeTierIndex = catalog?.tiers.findIndex((tier) => tier.code === subscription?.plan_code) ?? -1;
  const canChangePlan = hasPlan && ['active', 'trialing'].includes(subscription?.status) &&
    !subscription?.pending_plan_code && !subscription?.scheduled_change_action &&
    !subscription?.plan_change_review_needed && !awaitingUpgrade;

  return (
    <div className="billing-page">
      <div className="billing-heading">
        <div>
          <span className="billing-eyebrow">PADDLE SANDBOX</span>
          <h3>Plans and billing</h3>
          <p>Choose the capacity that fits your recommendation traffic. All paid plans include a seven day trial.</p>
        </div>
        <span className="billing-sandbox-badge"><ShieldCheck size={15}/> Test payments only</span>
      </div>

      <section className="card billing-current" aria-label="Current subscription">
        <div>
          <span className="billing-section-label">YOUR SUBSCRIPTION</span>
          <h4>{STATUS_LABELS[subscription?.status] || 'No paid plan yet'}</h4>
          <p>{subscription?.plan_code && subscription.plan_code !== 'trial'
            ? `${catalog?.tiers.find((tier) => tier.code === subscription.plan_code)?.name || subscription.plan_code} plan${subscription.current_interval ? ` · ${subscription.current_interval === 'year' ? 'Yearly' : 'Monthly'} billing` : ''}`
            : 'Choose a plan below to start a Paddle sandbox checkout.'}</p>
          {subscription?.scheduled_change_action === 'cancel' &&
            <p>Cancellation is scheduled. Your trial or paid access continues until Paddle ends the subscription.</p>}
          {subscription?.pending_plan_code && <p>
            {catalog?.tiers.find((tier) => tier.code === subscription.pending_plan_code)?.name || subscription.pending_plan_code}
            {' '}starts {new Date(subscription.pending_effective_at).toLocaleString()}. Current plan access continues until then. Billing frequency changes are available after this scheduled tier change takes effect.
          </p>}
          {subscription?.plan_change_review_needed &&
            <p>A previous plan change needs billing review. Your current access remains available.</p>}
          {hasPlan && subscription?.period_end &&
            <p>{subscription.scheduled_change_action === 'cancel' ? 'Access ends' : subscription.status === 'trialing' ? 'First payment' : 'Next renewal'}: {new Date(subscription.period_end).toLocaleString()}</p>}
        </div>
        <div className="billing-current-actions">
          <button className="btn btn-secondary btn-sm" type="button" onClick={refreshStatus}>
            <RefreshCw size={15}/> Refresh status
          </button>
          {hasPlan && <button className="btn btn-primary btn-sm" type="button" disabled={busy === 'portal'} onClick={() => manageSubscription('overview')}>
            <CreditCard size={15}/> Manage payment and subscription
          </button>}
          {hasPlan && subscription?.status === 'trialing' && subscription?.scheduled_change_action !== 'cancel' &&
            <button className="btn btn-secondary btn-sm" type="button" disabled={busy === 'portal'} onClick={() => manageSubscription('cancel')}>
              Cancel before trial ends
            </button>}
        </div>
      </section>

      <div className="billing-controls">
        <div>
          <span className="billing-section-label">COMPARE PLANS</span>
          <h4>Find your fit</h4>
        </div>
        <div className="billing-switch" role="group" aria-label="Billing frequency">
          <button type="button" className={interval === 'month' ? 'selected' : ''} onClick={() => setInterval('month')}>Monthly</button>
          <button type="button" className={interval === 'year' ? 'selected' : ''} onClick={() => setInterval('year')}>Yearly</button>
        </div>
      </div>

      {chosenPlan && !hasPlan && <div className="billing-message" role="status">
        You chose {catalog?.tiers.find((tier) => tier.code === chosenPlan)?.name || chosenPlan} with {interval === 'year' ? 'yearly' : 'monthly'} billing. Subscribe below to start your seven day trial.
      </div>}

      {message && <div className="billing-message" role="status">{message}
        {!loading && !paddle && <button className="btn btn-secondary btn-sm" type="button" onClick={() => scriptLoadFailed ? window.location.reload() : setRetry((value) => value + 1)}>{scriptLoadFailed ? 'Reload page' : 'Retry prices'}</button>}
      </div>}
      <div className="billing-grid">
        {loading ? <p className="billing-loading">Loading localized Paddle prices…</p> :
          catalog?.tiers.map((tier, tierIndex) => {
            const priceId = tier.priceId?.[interval];
            const changingFrequency = hasPlan && interval !== subscription.current_interval;
            const isCurrent = hasPlan && tierIndex === activeTierIndex && !changingFrequency;
            const isFrequencyChange = hasPlan && tierIndex === activeTierIndex && changingFrequency;
            const mixedChange = changingFrequency && tierIndex !== activeTierIndex;
            const isUpgrade = hasPlan && tierIndex > activeTierIndex;
            const isDowngrade = hasPlan && tierIndex < activeTierIndex;
            return <article className={`card billing-card ${tier.code === 'growth' ? 'billing-featured' : ''} ${!hasPlan && chosenPlan === tier.code ? 'billing-selected' : ''}`} key={tier.code}>
              {tier.code === 'growth' && <span className="billing-popular">POPULAR</span>}
              <h4>{tier.name}</h4>
              <p className="billing-description">{tier.description}</p>
              <div className="billing-price">{catalog.previewOnly ? 'Price available in sandbox' : prices[priceId]}</div>
              <span className="billing-period">{catalog.previewOnly ? 'Local UI preview' : `per ${interval === 'month' ? 'month' : 'year'} · Paddle localized total`}</span>
              <ul>{tier.features.map((feature) => <li key={feature}><Check size={15}/>{feature}</li>)}</ul>
              <button className="btn btn-primary" type="button"
                disabled={!!busy || !prices[priceId] || isCurrent || mixedChange || (hasPlan && !canChangePlan)}
                onClick={() => hasPlan ? changePlan(tier) : subscribe(tier)}>
                {catalog.previewOnly ? 'Checkout needs sandbox service'
                  : busy === tier.code ? 'Checking Paddle…'
                  : isCurrent ? 'Current plan'
                  : mixedChange ? 'Switch billing period first'
                  : subscription?.pending_plan_code === tier.code ? 'Scheduled for renewal'
                  : hasPlan && !canChangePlan ? 'Plan change unavailable'
                  : isFrequencyChange ? `Switch to ${interval === 'year' ? 'yearly' : 'monthly'} billing`
                  : isUpgrade ? `Upgrade to ${tier.name} now`
                  : isDowngrade ? `Schedule ${tier.name} at renewal`
                  : `Subscribe to ${tier.name}`}
              </button>
            </article>;
          })}
      </div>
      <p className="billing-footnote">Sandbox test cards: successful payment — 4242 4242 4242 4242; declined payment — 4000 0000 0000 0002.</p>
    </div>
  );
}
