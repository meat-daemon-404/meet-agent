import { useEffect, useId, useLayoutEffect, useRef, useState } from 'react';
import mermaid from 'mermaid';

mermaid.initialize({
  startOnLoad: false,
  // The preview has its own error UI; don't leave Mermaid's error SVG in document.body.
  suppressErrorRendering: true,
  theme: 'dark',
  securityLevel: 'strict',
  themeVariables: {
    primaryColor: '#1e293b',
    primaryTextColor: '#f1f5f9',
    primaryBorderColor: '#22d3ee',
    lineColor: '#94a3b8',
    secondaryColor: '#312e81',
    tertiaryColor: '#0f172a',
  },
});

type Preview = { code: string; svg: string } | { code: string; error: string };

export function MermaidView({ code }: { code: string }) {
  const uid = useId().replace(/[^a-zA-Z0-9]/g, '');
  const [preview, setPreview] = useState<Preview | null>(null);
  const stage = useRef<HTMLDivElement>(null);
  const [lastHeight, setLastHeight] = useState<number>();

  // Keep the editor below the preview steady while the next render is pending.
  useLayoutEffect(() => {
    if (stage.current) setLastHeight(stage.current.offsetHeight);
  }, [preview]);

  useEffect(() => {
    let cancelled = false;
    async function render() {
      try {
        const { svg } = await mermaid.render(`mmd_${uid}_${Date.now()}`, code);
        if (!cancelled) setPreview({ code, svg });
      } catch (e) {
        if (!cancelled) {
          setPreview({ code, error: e instanceof Error ? e.message : 'Mermaid 渲染失败' });
        }
      }
    }
    if (code.trim()) {
      void render();
    }
    return () => {
      cancelled = true;
    };
  }, [code, uid]);

  if (!code.trim()) return null;
  // A board switch can happen before the next diagram renderer has loaded.
  if (preview?.code !== code) {
    return (
      <div className="mermaid-stage" role="status" style={{ minHeight: lastHeight, color: '#94a3b8', fontSize: 12 }}>
        正在绘制白板…
      </div>
    );
  }

  if ('error' in preview) {
    return (
      <div className="mermaid-stage" ref={stage}>
        <div style={{ color: '#fda4af', fontSize: 12, marginBottom: 6 }}>图表语法预览降级：{preview.error}</div>
        <pre className="code-block">{code}</pre>
      </div>
    );
  }

  return <div className="mermaid-stage" ref={stage} dangerouslySetInnerHTML={{ __html: preview.svg }} />;
}
