import { useEffect, useState } from 'react';
import { Link, useNavigate } from 'react-router-dom';
import { CheckCircle2, Clock3 } from 'lucide-react';
import { getBillingStatus, onboardStatus } from '../api/client';
import { useAuth } from '../context/AuthContext';
import AccountPlanIdentity from '../components/AccountPlanIdentity';

export default function CheckoutWelcome() {
  const navigate = useNavigate();
  const { refreshPlan } = useAuth();
  const [plan, setPlan] = useState(null);
  const [nextRoute, setNextRoute] = useState('/onboarding/upload');
  const [checking, setChecking] = useState(true);
  const [error, setError] = useState('');
  const [retry, setRetry] = useState(0);

  useEffect(() => {
    let cancelled = false;
    let attempts = 0;
    let timer;
    async function check() {
      try {
        const result = await getBillingStatus();
        if (cancelled) return;
        setError('');
        if (['active', 'trialing'].includes(result.status) &&
            ['starter', 'growth', 'scale'].includes(result.plan_code) && !result.stale) {
          await refreshPlan();
          if (cancelled) return;
          const onboarding = await onboardStatus().catch(() => null);
          if (cancelled) return;
          const needsOnboarding = onboarding?.status === 'not_started' ||
            (!onboarding?.has_model && !['complete', 'completed', 'active'].includes(onboarding?.status));
          const route = needsOnboarding ? '/onboarding/upload' : '/dashboard';
          setNextRoute(route);
          setPlan(result);
          setChecking(false);
          timer = window.setTimeout(() => navigate(route, { replace: true }), 1600);
          return;
        }
      } catch (caught) {
        if (!cancelled) setError(caught.message || 'Could not check your subscription yet.');
      }
      attempts += 1;
      if (!cancelled) {
        if (attempts >= 10) setChecking(false);
        timer = window.setTimeout(check, attempts < 10 ? 3000 : 10000);
      }
    }
    check();
    return () => { cancelled = true; window.clearTimeout(timer); };
  }, [refreshPlan, navigate, retry]);

  return <main style={{ minHeight:'100vh', display:'grid', placeItems:'center', padding:24 }}>
    <div style={{ position:'fixed', top:20, right:24 }}><AccountPlanIdentity /></div>
    <section className="card" style={{ width:'min(100%, 540px)', padding:36, textAlign:'center' }}>
      {plan ? <CheckCircle2 size={42} color="#34d399" style={{ margin:'0 auto 18px' }}/>
        : <Clock3 size={42} color="#818cf8" style={{ margin:'0 auto 18px' }}/>} 
      <h2>{plan ? 'Your plan is ready' : checking ? 'Confirming your subscription' : 'Check your plan status'}</h2>
      <p style={{ margin:'14px 0 24px', color:'var(--text-secondary)', lineHeight:1.6 }}>
        {plan
          ? `Paddle confirmed your ${plan.plan_code === 'growth' ? 'Pro' : plan.plan_code === 'scale' ? 'Advanced' : 'Starter'} ${plan.status === 'trialing' ? 'trial' : 'subscription'}.`
          : error || (checking
            ? 'Paddle sends a signed confirmation to the server. Your plan will appear here when it arrives.'
            : 'Confirmation is taking longer than expected. This page will keep checking automatically. Please do not complete another checkout while the payment is being confirmed.')}
      </p>
      {plan ? <Link className="btn btn-primary" to={nextRoute}>{nextRoute.startsWith('/onboarding') ? 'Continue to onboarding' : 'Open dashboard'}</Link>
        : <button className="btn btn-primary" type="button" disabled={checking}
            onClick={() => { setError(''); setChecking(true); setRetry(value => value + 1); }}>
            {checking ? 'Checking confirmation…' : 'Check again'}
          </button>}
    </section>
  </main>;
}
