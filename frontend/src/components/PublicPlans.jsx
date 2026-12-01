import { useEffect, useState } from 'react';
import { Link } from 'react-router-dom';
import { initializePaddle } from '@paddle/paddle-js';
import { Check } from 'lucide-react';
import { getPublicBillingCatalog } from '../api/client';
import { paddleLoadErrorMessage } from '../utils/paddleLoadError';
import { useAuth } from '../context/AuthContext';
import '../pages/dashboard/Plans.css';

export default function PublicPlans() {
  const { user, planState } = useAuth();
  const [interval, setInterval] = useState('month');
  const [catalog, setCatalog] = useState(null);
  const [prices, setPrices] = useState({});
  const [error, setError] = useState('');

  useEffect(() => {
    let active = true;
    async function load() {
      try {
        const next = await getPublicBillingCatalog();
        if (next.environment !== 'sandbox' || !next.client_token?.startsWith('test_') || next.tiers?.length !== 3) {
          throw new Error('Paddle sandbox pricing is unavailable.');
        }
        const items = next.tiers.flatMap((tier) => ['month', 'year'].map((period) => ({ priceId: tier.priceId?.[period], quantity: 1 })));
        if (items.some((item) => !/^pri_[a-z0-9]{26}$/.test(item.priceId))) throw new Error('A Paddle price is missing.');
        const paddle = await initializePaddle({ environment: next.environment, token: next.client_token });
        if (!paddle) throw new Error('Paddle pricing could not load.');
        const preview = await paddle.PricePreview({
          items,
          ...(next.country_code ? { address: { countryCode: next.country_code } } : {}),
        });
        const totals = Object.fromEntries(preview.data.details.lineItems.map((item) => [item.price.id, item.formattedTotals.total]));
        if (items.some((item) => !totals[item.priceId])) throw new Error('Paddle did not return all prices.');
        if (active) { setCatalog(next); setPrices(totals); }
      } catch (err) {
        if (active) setError(paddleLoadErrorMessage(err));
      }
    }
    load();
    return () => { active = false; };
  }, []);

  return <section className="section" id="pricing" style={{ scrollMarginTop: 76 }}>
    <div className="container billing-page">
      <div className="billing-controls">
        <div><span className="billing-section-label">PLANS</span><h2>Choose your plan</h2>
          <p>Choose a plan, create your account, then complete Paddle sandbox checkout. The seven day trial starts after checkout.</p></div>
        <div className="billing-switch" role="group" aria-label="Billing frequency">
          <button type="button" className={interval === 'month' ? 'selected' : ''} onClick={() => setInterval('month')}>Monthly</button>
          <button type="button" className={interval === 'year' ? 'selected' : ''} onClick={() => setInterval('year')}>Yearly</button>
        </div>
      </div>
      {error && <div className="billing-message" role="status">{error}
        <button className="btn btn-secondary btn-sm" type="button" onClick={() => window.location.reload()}>Reload prices</button>
      </div>}
      <div className="billing-grid">
        {!catalog && !error && <p className="billing-loading">Loading localized Paddle prices…</p>}
        {catalog?.tiers.map((tier) => <article className={`card billing-card ${tier.code === 'growth' ? 'billing-featured' : ''}`} key={tier.code}>
          {tier.code === 'growth' && <span className="billing-popular">POPULAR</span>}
          <h4>{tier.name}</h4><p className="billing-description">{tier.description}</p>
          <div className="billing-price">{prices[tier.priceId[interval]]}</div>
          <span className="billing-period">per {interval === 'month' ? 'month' : 'year'} · Paddle localized total</span>
          <ul>{tier.features.map((feature) => <li key={feature}><Check size={15}/>{feature}</li>)}</ul>
          <Link className="btn btn-primary" to={`${!user ? '/signup' : ['active', 'trialing'].includes(planState.status?.status) ? '/dashboard/plans' : '/activate-plan'}?plan=${tier.code}&interval=${interval}`}>Choose {tier.name}</Link>
        </article>)}
      </div>
      <p className="billing-footnote">Already have an account? <Link to="/signin">Sign in</Link> to manage your plan and billing.</p>
    </div>
  </section>;
}
