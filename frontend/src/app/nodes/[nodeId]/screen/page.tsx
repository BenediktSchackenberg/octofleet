'use client';
import { useI18n } from "@/lib/i18n-context";
import { AlertTriangle, Gauge, Image as ImageIcon, Info, Lightbulb, Loader2, Lock, Monitor, Play, Square, XCircle } from "lucide-react";
import { INLINE_ICON, ColorDot } from "@/components/ui/inline-icon";
import { apiClient } from "@/lib/api-client";
import { apiWebSocketUrl } from "@/lib/api-config";

import { useEffect, useState, useRef, useCallback } from 'react';
import { useParams, useRouter } from 'next/navigation';
import { useNodeName } from '@/hooks/useNodeName';
import Link from 'next/link';
import { Section } from '@/components/ui/facts';



// close reasons that are a person's choice, not a failure: shown as an info line, not in red
const USER_ENDED = new Set(['stopped_by_user', 'declined', 'user_request']);

interface ScreenMessage {
  type: 'info' | 'frame' | 'error' | 'closed' | 'ping' | 'pong' | 'consent';
  data?: string;
  width?: number;
  height?: number;
  message?: string;
  state?: string;
  reason?: string;
  session_id?: string;
  node_id?: string;
  quality?: string;
  user?: string | null;
}

export default function ScreenViewerPage() {
  const { t } = useI18n();
  const params = useParams();
  const router = useRouter();
  const nodeId = params.nodeId as string;
  const nodeName = useNodeName(nodeId);
  
  const [sessionId, setSessionId] = useState<string | null>(null);
  const [status, setStatus] = useState<'idle' | 'connecting' | 'pending' | 'streaming' | 'error' | 'closed'>('idle');
  const [error, setError] = useState<string | null>(null);
  // how the session ended when that is no error (the user stopped or declined sharing, our own stop): a neutral line
  const [notice, setNotice] = useState<string | null>(null);
  const [stats, setStats] = useState({ frames: 0, fps: 0, latency: 0 });
  const [quality, setQuality] = useState('medium');
  const [maxFps, setMaxFps] = useState(15);
  // the agent asks the signed-on user first (device notifications: screen sharing consent required)
  const [consent, setConsent] = useState<{ asking: boolean; user: string | null }>({ asking: false, user: null });
  const consentUserRef = useRef<string | null>(null);
  
  const wsRef = useRef<WebSocket | null>(null);
  const canvasRef = useRef<HTMLCanvasElement>(null);
  const frameTotalRef = useRef(0);  // frames drawn in this session; the stats read it once a second
  const stoppingRef = useRef(false);   // the user's own Stop: its close is no error
  const closedToldRef = useRef(false); // the server said why the session ended
  
  const startSession = async () => {
    setStatus('connecting');
    setError(null);
    setNotice(null);
    stoppingRef.current = false;
    closedToldRef.current = false;
    frameTotalRef.current = 0;
    setStats({ frames: 0, fps: 0, latency: 0 });
    
    try {
      const token = localStorage.getItem('token');
      const response = await apiClient.post<{ session_id: string }>(`/screen/start/${nodeId}?quality=${quality}&max_fps=${maxFps}`, {}, { showErrorToast: false });
      
      if (!response) {
        throw new Error('Failed to start session');
      }
      
      setSessionId(response.session_id);
      consentUserRef.current = null;
      setConsent({ asking: false, user: null });
      setStatus('pending');
      
      // Connect WebSocket
      connectWebSocket(response.session_id, token!);
    } catch (err: any) {
      setError(err.message);
      setStatus('error');
    }
  };
  
  const connectWebSocket = (sid: string, token: string) => {
    const wsUrl = apiWebSocketUrl(`/screen/ws/${sid}?token=${token}`);
    
    const ws = new WebSocket(wsUrl);
    wsRef.current = ws;
    
    ws.onopen = () => {
    };
    
    ws.onmessage = (event) => {
      const msg: ScreenMessage = JSON.parse(event.data);
      handleMessage(msg);
    };
    
    ws.onerror = (err) => {
      console.error('WebSocket error:', err);
      setError(t("nodeTools.webSocketFailed"));
      setStatus('error');
    };
    
    ws.onclose = () => {
      // closed without a "closed" message (server restart, network): say so instead of waiting forever
      if (wsRef.current !== ws || stoppingRef.current || closedToldRef.current) return;
      setStatus('closed');
      setError(t("nodeTools.screenPage.connectionLost"));
    };
  };
  
  const handleMessage = useCallback((msg: ScreenMessage) => {
    switch (msg.type) {
      case 'info':
        if (msg.state === 'active') {
          setStatus('streaming');
        }
        break;
        
      case 'frame':
        if (msg.data) {
          renderFrame(msg.data, msg.width || 1920, msg.height || 1080);
          frameTotalRef.current++;
        }
        break;
        
      case 'error':
        setError(msg.message || t("nodeTools.unknownError"));
        setStatus('error');
        break;
        
      case 'consent':
        consentUserRef.current = msg.user ?? null;
        setConsent({ asking: msg.state === 'asking', user: msg.user ?? null });
        break;

      case 'closed':
        closedToldRef.current = true;
        setConsent({ asking: false, user: null });
        if (stoppingRef.current) break;   // our own Stop
        setStatus('closed');
        if (msg.reason && USER_ENDED.has(msg.reason)) setNotice(closeReasonText(msg.reason));
        else setError(closeReasonText(msg.reason));
        break;
        
      case 'ping':
        wsRef.current?.send(JSON.stringify({ type: 'pong' }));
        break;
    }
  }, [t]);

  // the server's reason codes (screen_session.close_session) as sentences; unknown ones as they are
  const closeReasonText = (reason?: string) => {
    switch (reason) {
      case 'timeout': return t("nodeTools.screenPage.closedTimeout");
      case 'agent_disconnected':
      case 'Agent disconnected': return t("nodeTools.screenPage.closedAgent");
      case 'user_request': return t("nodeTools.screenPage.closedStopped");
      case 'shutdown': return t("nodeTools.screenPage.closedShutdown");
      case 'declined': return t("nodeTools.screenPage.closedDeclined", { user: consentUserRef.current ? ` (${consentUserRef.current})` : '' });
      case 'stopped_by_user': return t("nodeTools.screenPage.closedStoppedByUser", { user: consentUserRef.current ? ` (${consentUserRef.current})` : '' });
      default: return reason || t("nodeTools.sessionClosed");
    }
  };
  
  const renderFrame = (base64: string, width: number, height: number) => {
    const canvas = canvasRef.current;
    if (!canvas) return;
    
    const ctx = canvas.getContext('2d');
    if (!ctx) return;
    
    // Set canvas size if needed
    if (canvas.width !== width || canvas.height !== height) {
      canvas.width = width;
      canvas.height = height;
    }
    
    // Draw frame
    const img = new Image();
    img.onload = () => {
      ctx.drawImage(img, 0, 0);
    };
    img.src = `data:image/jpeg;base64,${base64}`;
  };
  
  const stopSession = async () => {
    stoppingRef.current = true;
    if (sessionId) {
      try {
        const token = localStorage.getItem('token');
        await apiClient.delete(`/screen/session/${sessionId}`, { showErrorToast: false });
      } catch (err) {
        console.error('Error stopping session:', err);
      }
    }
    
    wsRef.current?.close();
    setStatus('idle');
    setSessionId(null);
  };
  
  // Cleanup on unmount
  useEffect(() => {
    return () => {
      wsRef.current?.close();
    };
  }, []);
  
  // Stats once a second while streaming: frames in this session and in the last second
  useEffect(() => {
    if (status !== 'streaming') return;
    let last = frameTotalRef.current;
    const interval = setInterval(() => {
      const total = frameTotalRef.current;
      const fps = total - last;  // computed here: the state updater runs later, after last moved on
      setStats((prev) => ({ ...prev, frames: total, fps }));
      last = total;
    }, 1000);
    return () => clearInterval(interval);
  }, [status]);

  // A node whose agent cannot capture the screen (the Linux agent) gets the reason, not a Start button
  // that would wait for frames that never come; an old bookmark to this page lands here too.
  const [screenSupported, setScreenSupported] = useState<boolean | null>(null);
  useEffect(() => {
    let active = true;
    apiClient.get<{ remote?: { screen?: boolean } }>(`/nodes/${encodeURIComponent(nodeId)}`, { showErrorToast: false })
      .then((d) => { if (active) setScreenSupported(d?.remote?.screen !== false); })
      .catch(() => { if (active) setScreenSupported(true); });
    return () => { active = false; };
  }, [nodeId]);

  // Keep-alive ping
  useEffect(() => {
    if (status !== 'streaming') return;
    
    const interval = setInterval(() => {
      wsRef.current?.send(JSON.stringify({ type: 'ping' }));
    }, 15000);
    
    return () => clearInterval(interval);
  }, [status]);
  
  if (screenSupported === false) {
    return (
      <div className="p-6 space-y-6">
        <nav className="flex items-center space-x-2 text-sm text-muted-foreground">
          <Link href="/" className="hover:text-foreground">{t("nav.dashboard")}</Link>
          <span>/</span>
          <Link href="/nodes" className="hover:text-foreground">{t("nav.nodes")}</Link>
          <span>/</span>
          <Link href={`/nodes/${nodeId}`} className="hover:text-foreground">{nodeName}</Link>
          <span>/</span>
          <span className="text-foreground">{t("nodeTools.tabs.screen")}</span>
        </nav>
        <h1 className="text-2xl font-bold flex items-center gap-2">
          <Monitor className="size-6" aria-hidden="true" />{t("nodeTools.screenPage.title", { node: nodeName })}
        </h1>
        <Section title={t("nodeTools.screenPage.unavailableTitle")} icon={Monitor} testId="screen-unavailable">
          <p className="max-w-3xl text-sm text-muted-foreground">{t("nodeTools.screenPage.unavailableLinux")}</p>
          <Link href={`/nodes/${nodeId}/terminal`} className="mt-3 inline-block text-sm text-primary hover:underline">{t("nodeTools.terminalPage.title")} →</Link>
        </Section>
      </div>
    );
  }

  return (
    <div className="p-6 space-y-4">
      {/* Breadcrumb */}
      <nav className="flex items-center space-x-2 text-sm text-muted-foreground">
        <Link href="/" className="hover:text-white">{t("nav.dashboard")}</Link>
        <span>/</span>
        <Link href="/nodes" className="hover:text-white">{t("nav.nodes")}</Link>
        <span>/</span>
        <Link href={`/nodes/${nodeId}`} className="hover:text-white">{nodeName}</Link>
        <span>/</span>
        <span className="text-white">{t("nodeTools.tabs.screen")}</span>
      </nav>
      
      {/* Header */}
      <div className="flex items-center justify-between">
        <h1 className="text-2xl font-bold flex items-center gap-2">
          <Monitor className="size-6" aria-hidden="true" />{t("nodeTools.screenPage.title", { node: nodeName })}
        </h1>
        
        <div className="flex items-center gap-4">
          {/* Quality selector */}
          {status === 'idle' && (
            <select
              value={quality}
              onChange={(e) => setQuality(e.target.value)}
              className="bg-zinc-800 text-white border border-zinc-600 rounded-md px-3 py-2 text-sm focus:outline-none focus:ring-2 focus:ring-blue-500"
            >
              <option value="low">{t("nodeTools.qualityLow")} (720p, 30%)</option>
              <option value="medium">{t("nodeTools.qualityMedium")} (1080p, 50%)</option>
              <option value="high">{t("nodeTools.qualityHigh")} (1440p, 75%)</option>
            </select>
          )}
          
          {/* FPS selector */}
          {status === 'idle' && (
            <select
              value={maxFps}
              onChange={(e) => setMaxFps(parseInt(e.target.value))}
              className="bg-zinc-800 text-white border border-zinc-600 rounded-md px-3 py-2 text-sm focus:outline-none focus:ring-2 focus:ring-blue-500"
            >
              <option value="5">5 FPS</option>{/* i18n-ignore */}
              <option value="10">10 FPS</option>{/* i18n-ignore */}
              <option value="15">15 FPS</option>{/* i18n-ignore */}
              <option value="20">20 FPS</option>{/* i18n-ignore */}
              <option value="30">30 FPS</option>{/* i18n-ignore */}
            </select>
          )}
          
          {/* Start/Stop button */}
          {status === 'idle' || status === 'error' || status === 'closed' ? (
            <button
              onClick={startSession}
              className="bg-blue-600 hover:bg-blue-700 text-white px-4 py-2 rounded-md font-medium transition-colors"
            >
              <Play className={INLINE_ICON} aria-hidden="true" />{t("nodeTools.startViewing")}
            </button>
          ) : (
            <button
              onClick={stopSession}
              className="bg-red-600 hover:bg-red-700 text-white px-4 py-2 rounded-md font-medium transition-colors"
            >
              <Square className={INLINE_ICON} aria-hidden="true" />{t("nodeTools.stop")}
            </button>
          )}
        </div>
      </div>
      
      {/* Status bar */}
      <div className="flex items-center gap-4 text-sm">
        <span className={`px-2 py-1 rounded ${
          status === 'streaming' ? 'bg-green-600' :
          status === 'pending' ? 'bg-yellow-600' :
          status === 'connecting' ? 'bg-blue-600' :
          status === 'error' ? 'bg-red-600' :
          'bg-zinc-600'
        }`}>
          {status === 'streaming' ? <><ColorDot className="mr-1.5 animate-pulse bg-white" />{t("nodeTools.liveBadge").toUpperCase()}</> :
           status === 'pending' ? <><Loader2 className="mr-1.5 inline size-4 animate-spin align-text-bottom" aria-hidden="true" />{t("nodeTools.waitingForAgent")}</> :
           status === 'connecting' ? <><Loader2 className="mr-1.5 inline size-4 animate-spin align-text-bottom" aria-hidden="true" />{t("nodeTools.connecting")}</> :
           status === 'error' ? <><XCircle className={INLINE_ICON} aria-hidden="true" />{t("common.error")}</> :
           status === 'closed' ? <><Square className={INLINE_ICON} aria-hidden="true" />{t("nodeTools.stopped")}</> :
           <><ColorDot className="mr-1.5 border border-white bg-transparent" />{t("nodeTools.ready")}</>}
        </span>
        
        {status === 'streaming' && (
          <>
            <span className="text-muted-foreground">
              <Gauge className={INLINE_ICON} aria-hidden="true" />{stats.fps} FPS {/* i18n-ignore */}
            </span>
            <span className="text-muted-foreground">
              <ImageIcon className={INLINE_ICON} aria-hidden="true" />{t("nodeTools.screenPage.frames", { count: stats.frames })}
            </span>
          </>
        )}
        
        {error && (
          <span className="text-red-400"><AlertTriangle className={INLINE_ICON} aria-hidden="true" />{error}</span>
        )}
        {notice && !error && (
          <span className="text-muted-foreground" data-testid="screen-closed-info"><Info className={INLINE_ICON} aria-hidden="true" />{notice}</span>
        )}
      </div>
      
      {/* Canvas container */}
      <div className="bg-zinc-900 rounded-lg overflow-hidden border border-border">
        {status === 'idle' ? (
          <div className="flex items-center justify-center h-96 text-muted-foreground">
            <div className="text-center">
              <Monitor className="mx-auto mb-4 size-16" aria-hidden="true" />
              <p>{t("nodeTools.screenPage.clickStart")}</p>
              <p className="text-sm mt-2">{t("nodeTools.screenPage.agentRequirement")}</p>
            </div>
          </div>
        ) : status === 'pending' ? (
          <div className="flex items-center justify-center h-96 text-muted-foreground">
            <div className="text-center">
              <Loader2 className="mx-auto mb-4 size-16 animate-spin" aria-hidden="true" />
              <p data-testid="screen-pending-text">{consent.asking
                ? t("nodeTools.screenPage.askingConsent", { user: consent.user ? ` (${consent.user})` : '' })
                : t("nodeTools.waitingForAgentConnect")}</p>
              <p className="text-sm mt-2">{t("nodeTools.sessionId", { id: sessionId ?? "" })}</p>
            </div>
          </div>
        ) : status === 'streaming' ? (
          <canvas
            ref={canvasRef}
            data-testid="screen-canvas"
            className="w-full h-auto"
            style={{ maxHeight: '80vh' }}
          />
        ) : (
          <div className="flex items-center justify-center h-96 text-muted-foreground" data-testid="screen-blank">
            <div className="text-center">
              <Monitor className="mx-auto mb-4 size-16" aria-hidden="true" />
              <p>{t("nodeTools.screenPage.clickStart")}</p>
            </div>
          </div>
        )}
      </div>
      
      {/* Info */}
      <div className="text-sm text-muted-foreground">
        <p><Lightbulb className={INLINE_ICON} aria-hidden="true" />{t("nodeTools.screenPage.hintCompression")}</p>
        <p><Lock className={INLINE_ICON} aria-hidden="true" />{t("nodeTools.screenPage.hintEncrypted")}</p>
      </div>
    </div>
  );
}
