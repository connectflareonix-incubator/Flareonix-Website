import React, { useState } from 'react';
import { useNavigate } from 'react-router-dom';
import axios from 'axios';
import { toast } from 'sonner';
import { API } from '@/config/constants';
import { apiError } from '@/components/admin/apiError';
import { AuthCard, authInput, authButton, authButtonStyle } from '@/components/admin/AuthCard';

export default function AdminResetPasswordPage() {
  const nav = useNavigate();
  const [token, setToken] = useState(() => window.sessionStorage.getItem('flareonix_admin_reset_token') || '');
  const [pwd, setPwd] = useState('');
  const [confirm, setConfirm] = useState('');
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState('');

  const submit = async (e) => {
    e.preventDefault();
    if (pwd !== confirm) { setError('The two passwords do not match.'); return; }
    setLoading(true);
    setError('');
    try {
      await axios.post(`${API}/admin/reset-password`, { token, new_password: pwd });
      window.sessionStorage.removeItem('flareonix_admin_reset_token');
      toast.success('Password updated. Sign in with your new password.');
      nav('/admin', { replace: true });
    } catch (err) {
      // A conflict means the token is spent or superseded. A server error may
      // also follow token consumption, so discard it and require a fresh link.
      if (err.response && (err.response.status === 409 || err.response.status >= 500)) {
        window.sessionStorage.removeItem('flareonix_admin_reset_token');
        setToken('');
      }
      setError(apiError(err, 'Could not reset the password.'));
    }
    setLoading(false);
  };

  return (
    <AuthCard title="Choose a new admin password" subtitle="At least 12 characters, with letters and numbers">
      {!token ? (
        <p className="text-red-400 text-sm text-center" data-testid="admin-reset-missing">This reset link is incomplete. Request a new one from the sign-in page.</p>
      ) : (
        <form onSubmit={submit} className="space-y-4" data-testid="admin-reset-form">
          <input type="password" value={pwd} onChange={(e) => setPwd(e.target.value)} placeholder="New password" minLength={12}
            className={authInput} required autoComplete="new-password" data-testid="admin-reset-password" />
          <input type="password" value={confirm} onChange={(e) => setConfirm(e.target.value)} placeholder="Confirm new password" minLength={12}
            className={authInput} required autoComplete="new-password" data-testid="admin-reset-confirm" />
          {error && <p className="text-red-400 text-xs" data-testid="admin-reset-error">{error}</p>}
          <button type="submit" disabled={loading} className={authButton} style={authButtonStyle} data-testid="admin-reset-submit">
            {loading ? 'Saving…' : 'Save new password'}
          </button>
        </form>
      )}
    </AuthCard>
  );
}
