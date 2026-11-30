import { Link } from 'react-router-dom';
import { useAuth } from '../context/AuthContext';
import './AccountPlanIdentity.css';

const PLAN_NAMES = { starter: 'Starter', growth: 'Pro', scale: 'Advanced' };

function planLabel({ status, loading, error }) {
  if (!status) return error ? 'Plan unavailable' : loading ? 'Checking plan...' : 'No plan';
  const name = PLAN_NAMES[status.plan_code];
  if (!name) return 'No plan';
  if (error || status.stale) return `${name} · checking`;
  if (status.status === 'canceled' || status.status === 'suspended') return 'No active plan';
  if (status.status === 'past_due') return `${name} · payment due`;
  if (status.scheduled_change_action === 'cancel') return `${name} · ending`;
  if (status.status === 'trialing') return `${name} trial`;
  return status.status === 'active' ? name : 'No active plan';
}

export default function AccountPlanIdentity({ showTenant = false, className = '' }) {
  const { user, planState } = useAuth();
  if (!user) return null;
  const label = planLabel(planState);
  const active = ['active', 'trialing'].includes(planState.status?.status) &&
    PLAN_NAMES[planState.status?.plan_code];

  return <div className={`account-plan-identity ${className}`}>
    <span className="account-plan-name" title={user.company_name}>{user.company_name || 'Account'}</span>
    <Link className={`account-plan-badge ${active ? 'is-active' : ''}`}
      to="/dashboard/plans" title="View plans and billing" aria-label={`Current plan: ${label}. View plans and billing`}>
      {label}
    </Link>
    {showTenant && user.tenant_id && <span className="account-plan-tenant">{user.tenant_id}</span>}
  </div>;
}
