import { useState } from 'react';
import { api } from '../api';
import type { ActionItem } from '../types';

type Props = {
  action: ActionItem;
  draft: string | null;
  onDraft: (value: string | null) => void;
};

export function ActionOwner({ action, draft, onDraft }: Props) {
  // Keep unconfirmed saves with their own row, even if another editor opens.
  const [pending, setPending] = useState<{ value: string; failed: boolean } | null>(null);
  const value = pending?.value ?? draft;
  const saving = pending !== null && !pending.failed;

  if (value === null) {
    return (
      <button
        type="button"
        className={`chip ${action.needs_owner ? 'warn' : 'violet'}`}
        style={{ cursor: 'pointer' }}
        onClick={() => onDraft(action.needs_owner ? '' : action.owner)}
      >
        {action.needs_owner ? '⚠️ 待认领（点击指派）' : `责任人：${action.owner}`}
      </button>
    );
  }

  const save = async (e: React.FormEvent) => {
    e.preventDefault();
    if (saving) return;
    if (!pending) onDraft(null);
    setPending({ value, failed: false });
    try {
      const result = await api.updateAction(action.id, { owner: value });
      if (result?.ok === true) {
        setPending(null);
        return;
      }
    } catch {
      // A lost response does not prove that the assignment was rejected.
    }
    setPending({ value, failed: true });
  };

  return (
    <form onSubmit={save} style={{ display: 'inline-flex', gap: 6, flexWrap: 'wrap' }}>
      <input
        className="input"
        style={{ width: 110, padding: '3px 7px', fontSize: 12 }}
        value={value}
        readOnly={saving}
        onChange={(e) => pending ? setPending({ ...pending, value: e.target.value }) : onDraft(e.target.value)}
        placeholder="输入责任人"
        aria-label="责任人"
        autoFocus
      />
      <button type="submit" className="btn sm primary" disabled={saving}>
        {saving ? '保存中…' : '保存'}
      </button>
      {pending?.failed && (
        <>
          <button type="button" className="btn sm" onClick={() => setPending(null)}>放弃草稿</button>
          <span role="alert" style={{ fontSize: 12, color: '#fcd34d', overflowWrap: 'anywhere' }}>
            未能确认保存。当前显示：{action.owner}。请核对后再试。
          </span>
        </>
      )}
    </form>
  );
}
