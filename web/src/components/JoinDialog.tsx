import { useId, useState, type FormEvent } from 'react';
import type { DiscoveredAgent, JoinSessionPayload } from '../types';
import { AppDialog } from './AppDialog';

interface Props {
  onClose: () => void;
  loading: boolean;
  agents: DiscoveredAgent[];
  onJoin: (payload: JoinSessionPayload) => Promise<void>;
}

const adapters = [
  { id: 'mumu-android', title: 'MuMu 模拟器', sub: 'Android 腾讯会议' },
  { id: 'simulator', title: '内置仿真剧本', sub: '无需安装腾讯会议' },
  { id: 'tencent-desktop', title: 'Windows 桌面端', sub: 'WASAPI 音频环回' },
  { id: 'voov-web', title: 'VooV Web 浏览器', sub: 'Playwright Chromium' },
] as const;

export function JoinDialog({ onClose, agents, onJoin, loading }: Props) {
  const formId = useId();
  const [adapter, setAdapter] = useState<JoinSessionPayload['adapter']>('mumu-android');
  const [meetingCode, setMeetingCode] = useState('');
  const [meetingTitle, setMeetingTitle] = useState('MeetAgent 产品技术评审与协同会');
  const [displayName, setDisplayName] = useState('Antigravity · AI参会助手');
  const [brain, setBrain] = useState('auto');
  const [password, setPassword] = useState('');
  const [workspaceDir, setWorkspaceDir] = useState('');
  const [enableTts, setEnableTts] = useState(true);
  const [enableVirtualCam, setEnableVirtualCam] = useState(true);
  const [sendJoinNotice, setSendJoinNotice] = useState(true);
  const [error, setError] = useState<string | null>(null);

  const handleSubmit = async (e: FormEvent<HTMLFormElement>) => {
    e.preventDefault();
    if (loading) return;
    setError(null);
    try {
      await onJoin({
        meeting_code: meetingCode.trim(),
        meeting_title: meetingTitle,
        display_name: displayName,
        adapter,
        brain,
        password: password || undefined,
        workspace_dir: workspaceDir.trim() || undefined,
        enable_tts: enableTts,
        enable_virtual_cam: enableVirtualCam,
        send_join_notice: sendJoinNotice,
      });
      onClose();
    } catch (err) {
      setError(err instanceof Error && err.message ? err.message : '入会失败');
    }
  };

  return (
    <AppDialog title="派遣 AI Agent 进入腾讯会议" onClose={onClose}>
      <form id={formId} className="dialog-body" onSubmit={handleSubmit}>
        <fieldset className="adapter-group">
          <legend className="field-label">参会通道</legend>
          <div className="dialog-grid">
            {adapters.map((item) => (
              <label key={item.id} className="adapter-choice">
                <input
                  type="radio"
                  name="adapter"
                  value={item.id}
                  checked={adapter === item.id}
                  onChange={() => setAdapter(item.id)}
                />
                <span>{item.title}<small>{item.sub}</small></span>
              </label>
            ))}
          </div>
        </fieldset>

        <div className="dialog-grid">
          <label>
            <span className="field-label">会议号</span>
            <input
              className="input"
              value={meetingCode}
              onChange={(e) => setMeetingCode(e.target.value)}
              placeholder="例如 123-456-789"
              required
              pattern=".*\S.*"
            />
          </label>
          <label>
            <span className="field-label">入会密码（选填）</span>
            <input
              className="input"
              type="password"
              value={password}
              onChange={(e) => setPassword(e.target.value)}
              placeholder="无密码可留空"
            />
          </label>
          <label>
            <span className="field-label">会议主题</span>
            <input className="input" value={meetingTitle} onChange={(e) => setMeetingTitle(e.target.value)} />
          </label>
          <label>
            <span className="field-label">可见参会名称（披露 AI 身份）</span>
            <input className="input" value={displayName} onChange={(e) => setDisplayName(e.target.value)} />
          </label>
          <label>
            <span className="field-label">Agent 大脑</span>
            <select className="select" value={brain} onChange={(e) => setBrain(e.target.value)}>
              <option value="auto">自动选择 (Auto)</option>
              {agents.map((a) => (
                <option key={a.id} value={a.id} disabled={!a.available}>
                  {a.name} ({a.protocol}) {a.available ? '✓' : '— 未安装'}
                </option>
              ))}
            </select>
          </label>
          <label>
            <span className="field-label">本地代码/文档工作区（选填）</span>
            <input
              className="input"
              value={workspaceDir}
              onChange={(e) => setWorkspaceDir(e.target.value)}
              placeholder="留空则挂载当前工作区目录"
            />
          </label>
        </div>

        <div className="join-options">
          <label>
            <input type="checkbox" checked={sendJoinNotice} onChange={(e) => setSendJoinNotice(e.target.checked)} />
            入会自动发送透明告知说明
          </label>
          <label>
            <input type="checkbox" checked={enableTts} onChange={(e) => setEnableTts(e.target.checked)} />
            启用 edge-tts 语音回复
          </label>
          <label>
            <input type="checkbox" checked={enableVirtualCam} onChange={(e) => setEnableVirtualCam(e.target.checked)} />
            启用虚拟摄像头动态状态卡片
          </label>
        </div>
      </form>
      {error && <div className="join-error" role="alert">{error}</div>}
      <footer className="dialog-footer">
        <button type="button" className="btn" onClick={onClose}>{loading ? '隐藏' : '取消'}</button>
        <button type="submit" form={formId} disabled={loading} className="btn primary">
          {loading ? '正在启动 Agent 并入会...' : '立即派遣 Agent 入会'}
        </button>
      </footer>
    </AppDialog>
  );
}
