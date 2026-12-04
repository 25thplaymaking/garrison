import React, { useCallback, useEffect, useState } from 'react';
import { useOutletContext } from 'react-router';
import { Copy, Download, Layers, Loader2, Pencil, RotateCcw, Save, Star, Trash2, Upload } from 'lucide-react';
import apiClient from '@/lib/apiClient';
import { Card, CardContent, CardHeader, CardTitle } from '@/components/ui/card';
import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { Input } from '@/components/ui/input';
import { Label } from '@/components/ui/label';
import { formatApiError } from '@/utils/errorMessages';
import useConfirmDialog from '@/hooks/useConfirmDialog';
import { toast } from '@/hooks/use-toast';

const SELECT_CLS = 'h-9 w-full border border-input bg-mil-bg-deep px-2 text-sm text-mil-fg';

/** A short, readable form of one changed value. */
export function describeValue(entry) {
  if (entry.removed) return 'removed';
  const { value } = entry;
  if (entry.path === 'mods' && Array.isArray(value)) return `${value.length} mod${value.length === 1 ? '' : 's'}`;
  if (Array.isArray(value)) return value.length ? value.map(String).join(', ').slice(0, 80) : 'none';
  if (typeof value === 'boolean') return value ? 'on' : 'off';
  if (value && typeof value === 'object') return JSON.stringify(value).slice(0, 80);
  const text = String(value ?? '');
  return text.length > 80 ? `${text.slice(0, 79)}…` : text || 'empty';
}

function SetupRow({ setup, setups, busy, onAction }) {
  const [renaming, setRenaming] = useState(false);
  const [name, setName] = useState(setup.name);
  const parentChoices = setups.filter((s) => s.id !== setup.id);
  const { summary } = setup;

  return (
    <li className="space-y-3 border border-mil-line bg-mil-bg-deep p-4">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div className="min-w-0 space-y-1">
          {renaming ? (
            <form
              className="flex gap-2"
              onSubmit={(e) => {
                e.preventDefault();
                onAction('rename', setup, { name }).then((ok) => ok && setRenaming(false));
              }}
            >
              <Input value={name} onChange={(e) => setName(e.target.value)} maxLength={100} aria-label="Setup name" required />
              <Button type="submit" size="sm" variant="commandPrimary" disabled={busy}>Save</Button>
              <Button type="button" size="sm" variant="commandOutline" onClick={() => { setRenaming(false); setName(setup.name); }}>Cancel</Button>
            </form>
          ) : (
            <div className="flex flex-wrap items-center gap-2">
              <span className="font-heading text-base font-semibold text-mil-bright">{setup.name}</span>
              {setup.is_default && (
                <Badge variant="outline" className="border-brand/40 text-[11px] text-brand-light">Default</Badge>
              )}
              <button type="button" className="text-mil-dim hover:text-mil-fg" onClick={() => setRenaming(true)} aria-label={`Rename ${setup.name}`}>
                <Pencil className="h-3.5 w-3.5" />
              </button>
            </div>
          )}
          <p className="text-xs text-mil-muted">
            {summary.scenario_id ? <>Scenario <code>{summary.scenario_id}</code> · </> : null}
            {summary.server_name ? <>Name “{summary.server_name}” · </> : null}
            {summary.mod_count} mod{summary.mod_count === 1 ? '' : 's'}
          </p>
          {setup.servers.length > 0 && (
            <p className="text-xs text-mil-dim">Last loaded on: {setup.servers.join(', ')}</p>
          )}
          {setup.error && <p className="text-xs text-red-300">{setup.error}</p>}
        </div>
        <div className="flex flex-wrap gap-2">
          <Button type="button" size="sm" variant="commandPrimary" disabled={busy} onClick={() => onAction('apply', setup)}>
            <Download aria-hidden="true" /> Load onto this server
          </Button>
          <Button type="button" size="sm" variant="commandOutline" disabled={busy} onClick={() => onAction('capture', setup)}>
            <Upload aria-hidden="true" /> Update from this server
          </Button>
        </div>
      </div>

      <div className="grid gap-3 md:grid-cols-[minmax(0,1fr)_auto] md:items-end">
        <div className="space-y-1.5">
          <Label htmlFor={`parent-${setup.id}`}>Based on</Label>
          <select
            id={`parent-${setup.id}`}
            className={SELECT_CLS}
            value={setup.parent_id}
            disabled={busy}
            onChange={(e) => onAction('reparent', setup, { parent_id: e.target.value })}
          >
            <option value="">Nothing (holds every value itself)</option>
            {parentChoices.map((s) => <option key={s.id} value={s.id}>{s.name}{s.is_default ? ' (default)' : ''}</option>)}
          </select>
        </div>
        <div className="flex flex-wrap gap-2">
          {!setup.is_default && (
            <Button type="button" size="sm" variant="commandOutline" disabled={busy} onClick={() => onAction('default', setup)}>
              <Star aria-hidden="true" /> Make default
            </Button>
          )}
          <Button type="button" size="sm" variant="commandOutline" disabled={busy} onClick={() => onAction('duplicate', setup)}>
            <Copy aria-hidden="true" /> Duplicate
          </Button>
          <Button type="button" size="sm" variant="commandDanger" disabled={busy} onClick={() => onAction('delete', setup)} aria-label={`Delete ${setup.name}`}>
            <Trash2 aria-hidden="true" />
          </Button>
        </div>
      </div>

      {setup.parent_id ? (
        <div className="space-y-1.5">
          <p className="text-xs text-mil-muted">
            Changes from <span className="text-mil-fg">{setup.parent_name}</span>. Everything else follows it.
          </p>
          {setup.overrides.length === 0 ? (
            <p className="text-xs text-mil-dim">No changes: this setup is the same as {setup.parent_name}.</p>
          ) : (
            <ul className="divide-y divide-mil-line border border-mil-line">
              {setup.overrides.map((entry) => (
                <li key={entry.path} className="flex flex-wrap items-center gap-2 px-3 py-1.5 text-xs">
                  <span className="min-w-[8rem] text-mil-fg">{entry.label}</span>
                  <span className="min-w-0 flex-1 truncate text-mil-muted" style={{ fontFamily: 'var(--font-mono)' }}>{describeValue(entry)}</span>
                  <Button
                    type="button"
                    size="sm"
                    variant="commandOutline"
                    disabled={busy}
                    onClick={() => onAction('reset', setup, { path: entry.path })}
                    title={`Use ${setup.parent_name}'s value`}
                  >
                    <RotateCcw aria-hidden="true" /> Use {setup.parent_name}&apos;s
                  </Button>
                </li>
              ))}
            </ul>
          )}
        </div>
      ) : (
        <p className="text-xs text-mil-dim">
          Holds all {setup.value_count} values itself.
          {setup.children.length > 0 && <> {setup.children.join(', ')} build{setup.children.length === 1 ? 's' : ''} on it.</>}
        </p>
      )}
      {setup.parent_id && setup.children.length > 0 && (
        <p className="text-xs text-mil-dim">{setup.children.join(', ')} build{setup.children.length === 1 ? 's' : ''} on it.</p>
      )}
    </li>
  );
}

/**
 * Server setups (issues #1 and #3): save this server's whole setup under a
 * name, build setups on a default that only store what they change, and load
 * any setup back onto a server.
 */
export default function ServerSetupsModule() {
  const { server, serverId, fetchServer } = useOutletContext();
  const [setups, setSetups] = useState([]);
  const [loaded, setLoaded] = useState(false);
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState(null);
  const [form, setForm] = useState({ name: '', parent_id: 'default', make_default: false });
  const { confirm, dialog: confirmDialog } = useConfirmDialog();

  const load = useCallback(async () => {
    try {
      const { data } = await apiClient.get('/setups');
      setSetups(Array.isArray(data?.setups) ? data.setups : []);
    } catch (err) {
      setMessage({ ok: false, text: formatApiError(err, 'Could not load setups.') });
    } finally {
      setLoaded(true);
    }
  }, []);

  useEffect(() => { load(); }, [load]);

  const run = useCallback(async (request, okText) => {
    setBusy(true);
    setMessage(null);
    try {
      const { data } = await request();
      if (Array.isArray(data?.setups)) setSetups(data.setups);
      if (okText) setMessage({ ok: true, text: typeof okText === 'function' ? okText(data) : okText });
      return true;
    } catch (err) {
      setMessage({ ok: false, text: formatApiError(err, 'That did not work.') });
      return false;
    } finally {
      setBusy(false);
    }
  }, []);

  const serverName = server?.name || 'this server';

  const onAction = useCallback(async (action, setup, extra = {}) => {
    switch (action) {
      case 'apply': {
        const ok = await confirm({
          title: `Load ${setup.name} onto ${serverName}?`,
          description: `The mod list, scenario, server name, admins and settings are replaced by ${setup.name}'s. Ports, RCON and passwords stay as they are. The server uses it from its next start.`,
          confirmLabel: 'Load setup',
        });
        if (!ok) return false;
        const done = await run(
          () => apiClient.post(`/setups/${setup.id}/apply`, { server_id: serverId }),
          (data) => `${data?.message || 'Loaded.'} Restart the server to use it.`,
        );
        if (done) {
          toast({ title: 'Setup loaded', description: `${setup.name} is on ${serverName}. Restart the server to use it.` });
          await load();
          // Silent refresh: a full one remounts this tab and drops the message.
          fetchServer?.(true);
        }
        return done;
      }
      case 'capture': {
        const ok = await confirm({
          title: `Update ${setup.name} from ${serverName}?`,
          description: setup.parent_id
            ? `${setup.name} will keep only what ${serverName} does differently from ${setup.parent_name}.`
            : `${setup.name} takes every value from ${serverName}.${setup.children.length ? ` ${setup.children.join(', ')} follow the change wherever they don't override it.` : ''}`,
          confirmLabel: 'Update setup',
        });
        if (!ok) return false;
        return run(() => apiClient.post(`/setups/${setup.id}/capture`, { server_id: serverId }), `${setup.name} updated from ${serverName}.`);
      }
      case 'reparent':
        return run(() => apiClient.patch(`/setups/${setup.id}`, { parent_id: extra.parent_id }), `${setup.name} now builds on ${setups.find((s) => s.id === extra.parent_id)?.name || 'nothing'}. Its values are unchanged.`);
      case 'rename':
        return run(() => apiClient.patch(`/setups/${setup.id}`, { name: extra.name }), 'Renamed.');
      case 'reset':
        return run(() => apiClient.post(`/setups/${setup.id}/reset`, { path: extra.path }), `That value follows ${setup.parent_name} again.`);
      case 'default':
        return run(() => apiClient.post(`/setups/${setup.id}/default`), `${setup.name} is the default. New setups and new servers start from it.`);
      case 'duplicate':
        return run(() => apiClient.post(`/setups/${setup.id}/duplicate`, { name: `${setup.name} copy` }), `Copied as “${setup.name} copy”.`);
      case 'delete': {
        const ok = await confirm({
          title: `Delete ${setup.name}?`,
          description: setup.children.length
            ? `${setup.children.join(', ')} build on it. They keep every value they have now.`
            : 'Servers keep their current settings.',
          confirmLabel: 'Delete setup',
          destructive: true,
        });
        if (!ok) return false;
        return run(() => apiClient.delete(`/setups/${setup.id}`), `${setup.name} deleted.`);
      }
      default:
        return false;
    }
  }, [confirm, fetchServer, load, run, serverId, serverName, setups]);

  const defaultSetup = setups.find((s) => s.is_default);
  // "default" means "the default setup"; with setups but no default it is
  // shown as standalone, which is what the server does with it.
  const parentValue = form.parent_id === 'default' && !defaultSetup && setups.length > 0 ? '' : form.parent_id;

  const save = async (event) => {
    event.preventDefault();
    const parentId = parentValue === 'default' ? undefined : parentValue;
    const ok = await run(
      () => apiClient.post('/setups', {
        name: form.name,
        server_id: serverId,
        parent_id: parentId,
        make_default: form.make_default,
      }),
      `Saved ${serverName} as “${form.name.trim()}”.`,
    );
    if (ok) setForm({ name: '', parent_id: 'default', make_default: false });
  };

  const applied = server?.setup;

  return (
    <div className="space-y-4">
      <Card className="border-zinc-800 bg-mil-bg-panel">
        <CardHeader className="pb-3">
          <CardTitle className="flex items-center gap-2 font-heading text-base text-brand-light">
            <Save className="h-5 w-5" /> Save this server as a setup
          </CardTitle>
        </CardHeader>
        <CardContent className="space-y-3">
          <p className="text-xs text-mil-muted">
            A setup is the mod list, scenario, server name, admins, game settings and startup options.
            Ports, RCON and passwords stay with each server. A setup based on another one only keeps what it changes,
            so editing the default carries into every setup that didn&apos;t change that value.
          </p>
          {applied?.name && (
            <p className="text-xs text-mil-fg">
              Last setup loaded here: <span className="text-brand-light">{applied.name}</span>
              {applied.applied_at ? ` (${new Date(applied.applied_at).toLocaleString()})` : ''}. Changes made since are not in the setup until you update it.
            </p>
          )}
          <form onSubmit={save} className="grid gap-3 md:grid-cols-[minmax(0,1fr)_minmax(0,1fr)_auto] md:items-end">
            <div className="space-y-1.5">
              <Label htmlFor="setup-name">Setup name</Label>
              <Input
                id="setup-name"
                value={form.name}
                onChange={(e) => setForm((p) => ({ ...p, name: e.target.value }))}
                placeholder="e.g. Op night"
                maxLength={100}
                required
              />
            </div>
            <div className="space-y-1.5">
              <Label htmlFor="setup-parent">Based on</Label>
              <select
                id="setup-parent"
                className={SELECT_CLS}
                value={parentValue}
                onChange={(e) => setForm((p) => ({ ...p, parent_id: e.target.value }))}
              >
                {defaultSetup && <option value="default">{defaultSetup.name} (default)</option>}
                {setups.length === 0
                  ? <option value="default">Nothing yet (becomes the default)</option>
                  : <option value="">Nothing (holds every value itself)</option>}
                {setups.filter((s) => !s.is_default).map((s) => <option key={s.id} value={s.id}>{s.name}</option>)}
              </select>
            </div>
            <Button type="submit" variant="commandPrimary" disabled={busy || !form.name.trim()}>
              {busy ? <Loader2 className="animate-spin" aria-hidden="true" /> : <Save aria-hidden="true" />} Save setup
            </Button>
            {setups.length > 0 && (
              <label className="flex items-center gap-2 text-xs text-mil-muted md:col-span-3">
                <input
                  type="checkbox"
                  checked={form.make_default}
                  onChange={(e) => setForm((p) => ({ ...p, make_default: e.target.checked }))}
                />
                Make it the default
              </label>
            )}
          </form>
          {message && <p role="status" className={`text-xs ${message.ok ? 'text-green-400' : 'text-red-300'}`}>{message.text}</p>}
        </CardContent>
      </Card>

      <Card className="border-zinc-800 bg-mil-bg-panel">
        <CardHeader className="pb-3">
          <CardTitle className="flex items-center gap-2 font-heading text-base text-brand-light">
            <Layers className="h-5 w-5" /> Setups
          </CardTitle>
        </CardHeader>
        <CardContent>
          {!loaded ? (
            <p className="text-xs text-mil-muted"><Loader2 className="inline h-3.5 w-3.5 animate-spin" /> Loading…</p>
          ) : setups.length === 0 ? (
            <p className="text-xs text-mil-muted">No setups yet. Save this server above; the first one becomes the default.</p>
          ) : (
            <ul className="space-y-3">
              {setups.map((setup) => (
                <SetupRow key={setup.id} setup={setup} setups={setups} busy={busy} onAction={onAction} />
              ))}
            </ul>
          )}
        </CardContent>
      </Card>
      {confirmDialog}
    </div>
  );
}
