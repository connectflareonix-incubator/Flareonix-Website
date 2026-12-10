import React, { useEffect, useRef, useState } from 'react';
import axios from 'axios';
import { MailCheck } from 'lucide-react';
import { API } from '@/config/constants';
import { apiError } from './apiError';
import { AuthCard, authButton, authButtonStyle } from './AuthCard';

export const ForgotPassword = ({ onBack }) => {
  const [loading, setLoading] = useState(false);
  const [sent, setSent] = useState(null);
  const [error, setError] = useState('');
  const [challengeToken, setChallengeToken] = useState('');
  const challengeRef = useRef(null);
  const widgetIdRef = useRef(null);

  useEffect(() => {
    const siteKey = process.env.REACT_APP_TURNSTILE_SITE_KEY;
    if (!siteKey || !challengeRef.current) {
      setError('Human verification is not configured. Password recovery is temporarily unavailable.');
      return undefined;
    }
    let cancelled = false;
    const renderWidget = () => {
      if (cancelled || !window.turnstile || !challengeRef.current || widgetIdRef.current !== null) return;
      widgetIdRef.current = window.turnstile.render(challengeRef.current, {
        sitekey: siteKey,
        action: 'admin_password_reset',
        callback: (token) => { setChallengeToken(token); setError(''); },
        'expired-callback': () => setChallengeToken(''),
        'error-callback': () => { setChallengeToken(''); setError('Human verification failed to load. Please retry.'); }
      });
    };
    const handleScriptError = () => {
      if (!cancelled) setError('Human verification could not load. Please try again.');
    };
    let script = document.querySelector('script[data-flareonix-turnstile]');
    if (window.turnstile) renderWidget();
    else {
      if (script?.dataset.flareonixState === 'failed') {
        script.remove();
        script = null;
      }
      if (!script) {
        script = document.createElement('script');
        script.src = 'https://challenges.cloudflare.com/turnstile/v0/api.js?render=explicit';
        script.async = true;
        script.defer = true;
        script.dataset.flareonixTurnstile = 'true';
        script.dataset.flareonixState = 'loading';
      }
      // Keep lifecycle markers even if this component unmounts while the script is loading.
      if (script.dataset.flareonixLifecycleObserved !== 'true') {
        script.dataset.flareonixLifecycleObserved = 'true';
        script.addEventListener('load', () => {
          script.dataset.flareonixState = 'loaded';
        }, { once: true });
        script.addEventListener('error', () => {
          script.dataset.flareonixState = 'failed';
        }, { once: true });
      }
      if (script.dataset.flareonixState === 'loaded') {
        handleScriptError();
      } else {
        script.addEventListener('load', renderWidget);
        script.addEventListener('error', handleScriptError);
        if (!script.isConnected) document.head.appendChild(script);
      }
    }
    return () => {
      cancelled = true;
      if (script) script.removeEventListener('load', renderWidget);
      if (script) script.removeEventListener('error', handleScriptError);
      if (widgetIdRef.current !== null && window.turnstile) {
        window.turnstile.remove(widgetIdRef.current);
        widgetIdRef.current = null;
      }
    };
  }, []);

  const send = async () => {
    if (!challengeToken) { setError('Complete the human verification first.'); return; }
    setLoading(true);
    setError('');
    try {
      const r = await axios.post(`${API}/admin/forgot-password`, { turnstile_token: challengeToken });
      setChallengeToken('');
      if (window.turnstile && widgetIdRef.current !== null) window.turnstile.reset(widgetIdRef.current);
      setSent(r.data);
    } catch (err) {
      setChallengeToken('');
      if (window.turnstile && widgetIdRef.current !== null) window.turnstile.reset(widgetIdRef.current);
      setError(apiError(err, 'Could not send the reset link. Please try again.'));
    }
    setLoading(false);
  };

  return (
    <AuthCard title="Reset admin password" subtitle="A one-time link goes to the recovery email on file">
      {sent ? (
        <div className="text-center space-y-2" data-testid="admin-forgot-sent">
          <MailCheck className="h-8 w-8 text-[#FF6B00] mx-auto" />
          <p className="text-white text-sm">Reset link sent to <strong>{sent.sent_to}</strong>.</p>
          <p className="text-white/50 text-xs">It works once and expires in {sent.expires_minutes} minutes.</p>
        </div>
      ) : (
        <>
          <div ref={challengeRef} className="flex justify-center" data-testid="admin-forgot-turnstile" />
          <button type="button" onClick={send} disabled={loading || !challengeToken} className={authButton} style={authButtonStyle} data-testid="admin-forgot-send">
            {loading ? 'Sending…' : 'Email me a reset link'}
          </button>
        </>
      )}
      {error && <p className="text-red-400 text-xs text-center" data-testid="admin-forgot-error">{error}</p>}
      <button type="button" onClick={onBack} className="block mx-auto text-xs text-white/50 hover:text-white" data-testid="admin-forgot-back">
        Back to sign in
      </button>
    </AuthCard>
  );
};

export default ForgotPassword;
