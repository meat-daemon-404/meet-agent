import type { EnvironmentReport } from '../types';
import { AppDialog } from './AppDialog';

interface Props {
  onClose: () => void;
  env: EnvironmentReport | null;
}

function Diagnostics({ env }: { env: EnvironmentReport }) {
  const devices = [
    ['腾讯会议桌面端', env.tencent_meeting_installed ? '已安装' : '未检测到（可使用内置仿真）'],
    ['MuMu 模拟器', env.mumu_installed ? (env.mumu_adb_path ? '已安装，检测到 ADB' : '已安装，未检测到 ADB') : '未检测到'],
    ['音频环回', env.audio_loopback_devices.length > 0 ? '检测到环回设备' : '未检测到'],
    ['虚拟音频线', env.has_virtual_audio_cable ? '已检测到' : '未检测到'],
    ['虚拟摄像头', env.has_virtual_camera ? env.virtual_camera_backend || '已检测到' : '仅工作台预览'],
  ];

  return (
    <section className="hero-card">
      <strong>本机环境诊断 ({env.platform})</strong>
      {devices.map(([name, status]) => (
        <div key={name}>{name}：{status}</div>
      ))}
      {env.warnings.map((warning, i) => (
        <div key={i} style={{ color: 'var(--accent-amber)' }}>{warning}</div>
      ))}
    </section>
  );
}

export function McpDialog({ onClose, env }: Props) {
  const mcpSnippet = JSON.stringify(
    {
      mcpServers: {
        'meet-agent': {
          type: 'http',
          url: 'http://127.0.0.1:8765/mcp',
        },
      },
    },
    null,
    2,
  );

  return (
    <AppDialog title="外部 Agent 接入与本机音视频体检" onClose={onClose}>
      <div className="dialog-body">
        {env ? <Diagnostics env={env} /> : <div role="status">暂未获取本机环境诊断。</div>}
        <section className="hero-card">
          <strong>方式一：Antigravity （agy）原生插件或 ACP 接入</strong>
          <div>MeetAgent 已内置 agy acp 与 agy --output-format stream-json 双引擎，并附带标准 Antigravity 插件目录：</div>
          <pre className="code-block">agy plugin install ./plugins/meet-agent</pre>
        </section>
        <section className="hero-card">
          <strong>方式二：通用 Streamable HTTP MCP 接入</strong>
          <div>
            将以下配置加入支持 MCP 的客户端（Claude Code / Cursor / OpenCode / Codex），即可调用
            meeting_join、meeting_get_state、meeting_record_memory、meeting_upsert_artifact、
            meeting_resolve_question、meeting_send_chat、meeting_speak。
          </div>
          <pre className="code-block">{mcpSnippet}</pre>
        </section>
      </div>
    </AppDialog>
  );
}
