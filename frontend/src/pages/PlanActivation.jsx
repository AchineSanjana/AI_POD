import { Link, Navigate, useNavigate, useSearchParams } from 'react-router-dom';
import { useAuth } from '../context/AuthContext';
import Plans from './dashboard/Plans';

export default function PlanActivation() {
  const { user, planState, logout } = useAuth();
  const navigate = useNavigate();
  const [searchParams] = useSearchParams();

  if (user && !user.billing_required) return <Navigate to="/dashboard" replace />;
  if (user?.billing_required && !planState.status && planState.loading) {
    return <main style={{ minHeight: '100vh', display: 'grid', placeItems: 'center' }}>Checking your subscription…</main>;
  }
  if (['active', 'trialing'].includes(planState.status?.status) &&
      ['starter', 'growth', 'scale'].includes(planState.status?.plan_code)) {
    return <Navigate to="/dashboard/plans" replace />;
  }

  return <main style={{ minHeight: '100vh', padding: '32px 24px 60px' }}>
    <header style={{ maxWidth: 1180, margin: '0 auto 36px', display: 'flex', justifyContent: 'space-between', alignItems: 'center', gap: 16 }}>
      <Link to="/" style={{ fontFamily: 'Outfit', fontSize: 22, fontWeight: 800 }}>AI<span className="gradient-text">_POD</span></Link>
      <div style={{ display: 'flex', alignItems: 'center', gap: 16 }}>
        <span style={{ color: 'var(--text-secondary)', fontSize: 13 }}>{user?.email}</span>
        <button className="btn btn-secondary btn-sm" type="button" onClick={() => { logout(); navigate('/signin'); }}>Sign out</button>
      </div>
    </header>
    <div style={{ maxWidth: 1180, margin: '0 auto 28px' }}>
      <span className="billing-section-label">FINISH ACCOUNT SETUP</span>
      <h1 style={{ margin: '8px 0' }}>Activate your plan</h1>
      <p>Choose your plan and complete Paddle sandbox checkout. Your seven day trial starts when Paddle confirms the subscription. Then your onboarding steps and dashboard unlock.</p>
      {searchParams.get('plan') && <p>Your selected plan is highlighted below. You can still choose a different one.</p>}
    </div>
    <Plans />
  </main>;
}
