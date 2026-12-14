import { useLayoutEffect, useRef, useState } from 'react';

type DeliveryDraft = {
  id: number;
  source: string;
  text: string;
  pending: boolean;
};

export function useDeliveryDrafts(sessionId: string | undefined, action: string) {
  const nextId = useRef(0);
  const [drafts, setDrafts] = useState<DeliveryDraft[]>([]);

  useLayoutEffect(() => {
    setDrafts([]);
  }, [sessionId]);

  const dismiss = (id: number) => setDrafts((items) => items.filter((item) => item.id !== id));

  async function send(source: string, text: string, request: () => Promise<{ ok: boolean }>) {
    const id = ++nextId.current;
    setDrafts((items) => [...items, { id, source, text, pending: true }]);
    try {
      if ((await request())?.ok === true) {
        dismiss(id);
        return;
      }
    } catch {
      // A lost response doesn't tell us whether the meeting received the text.
    }
    // Only update the original entry. Never reinsert a dismissed or previous-session draft.
    setDrafts((items) => items.map((item) => item.id === id ? { ...item, pending: false } : item));
  }

  const notice = drafts.length > 0 && (
    <details style={{ color: 'var(--accent-amber)', fontSize: 12 }}>
      <summary style={{ cursor: 'pointer' }}>
        <span role="status">{action}{drafts.some((d) => !d.pending) ? '未确认' : '等待确认'}（{drafts.length}）</span>
        {' · 查看原文'}
      </summary>
      <div className="scroller" style={{ maxHeight: 150, overflowWrap: 'anywhere' }}>
        <p style={{ margin: '4px 0 0' }}>内容可能已送达，请先核对。不会自动重发，原文仅在本页本场会议保留。</p>
        {drafts.map((draft) => (
          <div key={draft.id} style={{ marginTop: 8 }}>
            <label>
              {draft.source} · {draft.pending ? '等待回执' : '未确认'}
              <textarea
                className="textarea"
                rows={2}
                readOnly
                value={draft.text}
                onFocus={(e) => e.currentTarget.select()}
              />
            </label>
            <button type="button" className="btn sm" onClick={() => dismiss(draft.id)}>移除本地副本</button>
          </div>
        ))}
      </div>
    </details>
  );

  return { send, notice };
}
