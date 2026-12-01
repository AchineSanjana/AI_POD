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
  const [delayed, setDelayed] = useState(false);
  const [error, setError] = useState('');
  const [lastChecked, setLastChecked] = useState(null);

  useEffect(() => {
    let cancelled = false;
    let attempts = 0;
    let timer;
    async function check() {
      try {
        const result = await getBillingStatus();
        if (cancelled) return;
        setLastChecked(new Date());
        setError('');
        if (['active', 'trialing'].includes(result.status) &&
            ['starter', 'growth', 'scale'].includes(result.plan_code) && !result.stale) {
          await refreshPlan();
          if (cancelled) return;
          const onboarding = await onboardStatus().catch(() => null);
          if (cancelled) return;
          const needsOnboarding = !onboarding?.has_model;
          const route = needsOnboarding ? '/onboarding/upload' : '/dashboard';
          setNextRoute(route);
          setPlan(result);
          timer = window.setTimeout(() => navigate(route, { replace: true }), 1600);
          return;
        }
      } catch (caught) {
        if (!cancelled) {
          setLastChecked(new Date());
          setError(caught.message || 'Could not check your subscription yet.');
        }
      }
      attempts += 1;
      if (!cancelled) {
        setDelayed(attempts >= 10);
        timer = window.setTimeout(check, 3000);
      }
    }
    check();
    return () => { cancelled = true; window.clearTimeout(timer); };
  }, [refreshPlan, navigate]);

  return <main style={{ minHeight:'100vh', display:'grid', placeItems:'center', padding:24 }}>
    <div style={{ position:'fixed', top:20, right:24 }}><AccountPlanIdentity /></div>
    <section className="card" aria-live="polite" style={{ width:'min(100%, 540px)', padding:36, textAlign:'center' }}>
      {plan ? <CheckCircle2 size={42} color="#34d399" style={{ margin:'0 auto 18px' }}/>
        : <Clock3 size={42} color="#818cf8" style={{ margin:'0 auto 18px' }}/>} 
      <h2>{plan ? 'Your plan is ready' : 'Activating your plan'}</h2>
      <p style={{ margin:'14px 0 24px', color:'var(--text-secondary)', lineHeight:1.6 }}>
        {plan
          ? `Paddle confirmed your ${plan.plan_code === 'growth' ? 'Pro' : plan.plan_code === 'scale' ? 'Advanced' : 'Starter'} ${plan.status === 'trialing' ? 'trial' : 'subscription'}.`
          : error || (delayed
            ? 'Paddle has not confirmed this subscription yet. We are still checking. Do not repeat checkout while its result is uncertain; ask your account administrator to check the sandbox webhook delivery in Paddle Events > Notifications.'
            : 'Waiting for Paddle to confirm your subscription. You will continue automatically when your plan is ready.')}
      </p>
      {!plan && delayed && lastChecked && <p style={{ color:'var(--text-secondary)', fontSize:13 }}>
        Last checked at {lastChecked.toLocaleTimeString()}.
      </p>}
      {plan ? <Link className="btn btn-primary" to={nextRoute}>{nextRoute.startsWith('/onboarding') ? 'Continue to onboarding' : 'Open dashboard'}</Link>
        : null}
    </section>
  </main>;
}
