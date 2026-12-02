import React, { useCallback, useEffect, useState } from 'react';
import { Loader2, Mail, Plus, Send, Trash2 } from 'lucide-react';
import apiClient from '@/lib/apiClient';
import { Card, CardContent, CardHeader, CardTitle } from '@/components/ui/card';
import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { Input } from '@/components/ui/input';
import { Label } from '@/components/ui/label';
import { formatApiError } from '@/utils/errorMessages';

/**
 * Addresses that receive server-down alerts by email, with the crash
 * analysis's likely cause in the body. The mail server itself is set in
 * .env (SMTP_*), so the password never passes through the browser.
 */
export default function AlertEmailsCard() {
  const [state, setState] = useState({ configured: false, sender: '', recipients: [] });
  const [loaded, setLoaded] = useState(false);
  const [address, setAddress] = useState('');
  const [busy, setBusy] = useState(false);
  const [testing, setTesting] = useState(null);
  const [message, setMessage] = useState(null);

  const load = useCallback(async () => {
    try {
      const { data } = await apiClient.get('/alerts/email');
      setState({
        configured: Boolean(data?.configured),
        sender: data?.sender || '',
        recipients: Array.isArray(data?.recipients) ? data.recipients : [],
      });
    } catch (err) {
      setMessage({ ok: false, text: formatApiError(err, 'Could not load alert emails.') });
    } finally {
      setLoaded(true);
    }
  }, []);

  useEffect(() => { load(); }, [load]);

  const add = async (event) => {
    event.preventDefault();
    setBusy(true);
    setMessage(null);
    try {
      await apiClient.post('/alerts/email', { address });
      setAddress('');
      await load();
    } catch (err) {
      setMessage({ ok: false, text: formatApiError(err, 'Could not add the address.') });
    } finally {
      setBusy(false);
    }
  };

  const test = async (entry) => {
    setMessage(null);
    setTesting(entry.id);
    try {
      const { data } = await apiClient.post(`/alerts/email/${entry.id}/test`);
      setMessage({ ok: Boolean(data?.ok), text: data?.message || 'Test finished.' });
    } catch (err) {
      setMessage({ ok: false, text: formatApiError(err, 'Test failed.') });
    } finally {
      setTesting(null);
    }
  };

  const remove = async (entry) => {
    try {
      await apiClient.delete(`/alerts/email/${entry.id}`);
      await load();
    } catch (err) {
      setMessage({ ok: false, text: formatApiError(err, 'Could not remove the address.') });
    }
  };

  return (
    <Card className="border-zinc-800 bg-mil-bg-panel">
      <CardHeader className="pb-3">
        <div className="flex items-center justify-between">
          <CardTitle className="flex items-center gap-2 font-heading text-base text-brand-light">
            <Mail className="h-5 w-5" /> Email alerts
          </CardTitle>
          {loaded && (
            state.configured ? (
              <Badge variant="outline" className="border-green-600/30 text-[11px] text-green-400">
                Sending as {state.sender}
              </Badge>
            ) : (
              <Badge variant="outline" className="border-amber-600/30 text-[11px] text-amber-400">
                Mail server not set up
              </Badge>
            )
          )}
        </div>
      </CardHeader>
      <CardContent className="space-y-4">
        <p className="text-xs text-mil-muted">
          When a server crashes or fails to start, each address below gets one email with the likely cause from the
          crash analysis.
          {loaded && !state.configured && (
            <>
              {' '}To turn it on, set <code>SMTP_HOST</code>, <code>SMTP_USERNAME</code> and <code>SMTP_PASSWORD</code> in
              the panel&apos;s <code>.env</code> and restart Garrison. For Gmail, use <code>smtp.gmail.com</code> and an
              app password.
            </>
          )}
        </p>
        {state.recipients.length > 0 && (
          <ul className="divide-y divide-mil-line border border-mil-line">
            {state.recipients.map((entry) => (
              <li key={entry.id} className="flex flex-wrap items-center gap-2 px-3 py-2 text-xs">
                <span className="min-w-0 flex-1 truncate text-mil-fg" style={{ fontFamily: 'var(--font-mono)' }}>{entry.address}</span>
                <Button
                  type="button"
                  size="sm"
                  variant="commandOutline"
                  onClick={() => test(entry)}
                  disabled={!state.configured || testing === entry.id}
                >
                  {testing === entry.id ? <Loader2 className="animate-spin" aria-hidden="true" /> : <Send aria-hidden="true" />} Test
                </Button>
                <Button type="button" size="sm" variant="commandDanger" onClick={() => remove(entry)} aria-label={`Remove ${entry.address}`}>
                  <Trash2 aria-hidden="true" />
                </Button>
              </li>
            ))}
          </ul>
        )}
        <form onSubmit={add} className="grid gap-3 md:grid-cols-[1fr_auto] md:items-end">
          <div className="space-y-1.5">
            <Label htmlFor="alert-email">Email address</Label>
            <Input
              id="alert-email"
              type="email"
              value={address}
              onChange={(e) => setAddress(e.target.value)}
              placeholder="admin@example.com"
              required
              maxLength={254}
            />
          </div>
          <Button type="submit" variant="commandPrimary" disabled={busy}>
            {busy ? <Loader2 className="animate-spin" aria-hidden="true" /> : <Plus aria-hidden="true" />}
            Add address
          </Button>
        </form>
        {message && <p role="status" className={`text-xs ${message.ok ? 'text-green-400' : 'text-red-300'}`}>{message.text}</p>}
      </CardContent>
    </Card>
  );
}
