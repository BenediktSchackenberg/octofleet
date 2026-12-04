'use client';

import { useI18n } from "@/lib/i18n-context";
import { AlertTriangle, FileText, Lightbulb, Loader2, Lock, Monitor, Play, Square, Timer, XCircle } from "lucide-react";
import { INLINE_ICON, ColorDot } from "@/components/ui/inline-icon";
import { useParams } from 'next/navigation';
import { useNodeName } from '@/hooks/useNodeName';
import { useState, useEffect, useRef, useCallback } from 'react';
import Link from 'next/link';
import { API_URL, apiWebSocketUrl } from '@/lib/api-config';
// xterm's own styles: without them its hidden measuring spans (a character repeated 32 times, e.g. "hhhh")
// and its input textarea show as text above the terminal
import '@xterm/xterm/css/xterm.css';

interface ShellMessage {
  type: 'info' | 'output' | 'error' | 'closed' | 'exit' | 'ping' | 'pong';
  data?: string;
  state?: string;
  message?: string;
  reason?: string;
  code?: number;
  shell_type?: string;
}

export default function ShellPage() {
  const { t } = useI18n();
  const params = useParams();
  const nodeId = params.nodeId as string;
  const nodeName = useNodeName(nodeId);
  
  const [status, setStatus] = useState<'idle' | 'connecting' | 'pending' | 'active' | 'error' | 'closed'>('idle');
  const [sessionId, setSessionId] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [shellType, setShellType] = useState<'powershell' | 'cmd' | 'bash'>('powershell');
  const [commandCount, setCommandCount] = useState(0);
  
  const terminalRef = useRef<HTMLDivElement>(null);
  const wsRef = useRef<WebSocket | null>(null);
  const xtermRef = useRef<any>(null);
  const fitAddonRef = useRef<any>(null);
  
  // Start shell session
  const startSession = async () => {
    setStatus('connecting');
    setError(null);
    
    try {
      const token = localStorage.getItem('token');
      const res = await fetch(
        `${API_URL}/api/v1/shell/start/${nodeId}?shell_type=${shellType}`,
        {
          method: 'POST',
          headers: {
            'Authorization': `Bearer ${token}`,
            'Content-Type': 'application/json'
          }
        }
      );
      
      // a refused start (no permission, unknown node) has no session: say why instead of opening a socket for it
      const data = await res.json().catch(() => ({})) as { session_id?: string; detail?: unknown };
      if (!res.ok || !data.session_id) {
        throw new Error(typeof data.detail === 'string' ? data.detail : t("nodeTools.startFailed"));
      }
      setSessionId(data.session_id);
      setStatus('pending');
      
      // Initialize terminal
      await initTerminal();
      
      // Connect WebSocket
      connectWebSocket(data.session_id, token!);
      
    } catch (err: any) {
      setError(err.message);
      setStatus('error');
    }
  };
  
  // Initialize xterm.js
  const initTerminal = async () => {
    if (xtermRef.current || !terminalRef.current) return;
    
    // Dynamically import xterm
    const { Terminal } = await import('@xterm/xterm');
    const { FitAddon } = await import('@xterm/addon-fit');
    
    const term = new Terminal({
      cursorBlink: true,
      fontSize: 14,
      fontFamily: 'Consolas, "Courier New", monospace',
      theme: {
        background: '#1e1e2e',
        foreground: '#cdd6f4',
        cursor: '#f5e0dc',
        selectionBackground: '#585b70',
        black: '#45475a',
        red: '#f38ba8',
        green: '#a6e3a1',
        yellow: '#f9e2af',
        blue: '#89b4fa',
        magenta: '#f5c2e7',
        cyan: '#94e2d5',
        white: '#bac2de',
        brightBlack: '#585b70',
        brightRed: '#f38ba8',
        brightGreen: '#a6e3a1',
        brightYellow: '#f9e2af',
        brightBlue: '#89b4fa',
        brightMagenta: '#f5c2e7',
        brightCyan: '#94e2d5',
        brightWhite: '#a6adc8'
      }
    });
    
    const fitAddon = new FitAddon();
    term.loadAddon(fitAddon);
    
    term.open(terminalRef.current);
    fitAddon.fit();
    
    // Handle input
    term.onData((data: string) => {
      if (wsRef.current?.readyState === WebSocket.OPEN) {
        wsRef.current.send(JSON.stringify({ type: 'input', data }));
        setCommandCount(c => c + 1);
      }
    });
    
    // Handle resize
    const handleResize = () => {
      fitAddon.fit();
      if (wsRef.current?.readyState === WebSocket.OPEN) {
        wsRef.current.send(JSON.stringify({
          type: 'resize',
          cols: term.cols,
          rows: term.rows
        }));
      }
    };
    
    window.addEventListener('resize', handleResize);
    
    xtermRef.current = term;
    fitAddonRef.current = fitAddon;
    
    term.writeln('\x1b[1;34mOctofleet Remote Shell\x1b[0m');
    term.writeln('\x1b[90mConnecting to ' + nodeId + '...\x1b[0m');
    term.writeln('');
  };
  
  // Connect WebSocket
  const connectWebSocket = (sid: string, token: string) => {
    const wsUrl = apiWebSocketUrl(`/shell/ws/${sid}`);
    
    const ws = new WebSocket(wsUrl);
    wsRef.current = ws;
    
    ws.onopen = () => {
      // Send auth token as first message instead of in URL query string
      ws.send(JSON.stringify({ type: 'auth', token }));
    };
    
    ws.onmessage = (event) => {
      const msg: ShellMessage = JSON.parse(event.data);
      handleMessage(msg);
    };
    
    ws.onerror = (err) => {
      console.error('WebSocket error:', err);
      setError(t("nodeTools.webSocketFailed"));
      setStatus('error');
    };
    
    ws.onclose = () => {
      if (status === 'active') {
        setStatus('closed');
      }
    };
  };
  
  // Handle incoming messages
  const handleMessage = useCallback((msg: ShellMessage) => {
    switch (msg.type) {
      case 'info':
        if (msg.state === 'active') {
          setStatus('active');
          xtermRef.current?.writeln('\x1b[1;32m✓ Connected!\x1b[0m');
          xtermRef.current?.writeln('');
          // the agent's pseudo console starts at 120x30: give it the terminal's real size at once (else only
          // a window resize sent it)
          const term = xtermRef.current;
          if (term) wsRef.current?.send(JSON.stringify({ type: 'resize', cols: term.cols, rows: term.rows }));
        }
        break;
        
      case 'output':
        if (msg.data) {
          xtermRef.current?.write(msg.data);
        }
        break;
        
      case 'error':
        setError(msg.message || t("nodeTools.unknownError"));
        xtermRef.current?.writeln(`\x1b[1;31mError: ${msg.message}\x1b[0m`);
        break;
        
      case 'exit':
        xtermRef.current?.writeln('');
        xtermRef.current?.writeln(`\x1b[90mProcess exited with code ${msg.code}\x1b[0m`);
        setStatus('closed');
        break;
        
      case 'closed':
        setStatus('closed');
        // a Stop by the user is no error; any other reason (timeout, agent gone) is shown
        if (msg.reason !== 'user_stopped') {
          setError(msg.reason || t("nodeTools.sessionClosed"));
          xtermRef.current?.writeln('');
          xtermRef.current?.writeln(`\x1b[1;33mSession closed: ${msg.reason}\x1b[0m`);
        }
        break;
        
      case 'ping':
        wsRef.current?.send(JSON.stringify({ type: 'pong' }));
        break;
    }
  }, [t]);
  
  // Stop session
  const stopSession = async () => {
    if (sessionId) {
      try {
        const token = localStorage.getItem('token');
        await fetch(`${API_URL}/api/v1/shell/stop/${sessionId}`, {
          method: 'POST',
          headers: { 'Authorization': `Bearer ${token}` }
        });
      } catch (err) {
        console.error('Error stopping session:', err);
      }
    }
    
    wsRef.current?.close();
    setSessionId(null);
    setStatus('idle');
    setCommandCount(0);
    
    // Clear terminal
    if (xtermRef.current) {
      xtermRef.current.dispose();
      xtermRef.current = null;
    }
  };
  
  // Cleanup on unmount
  useEffect(() => {
    return () => {
      wsRef.current?.close();
      xtermRef.current?.dispose();
    };
  }, []);
  
  // Keep-alive ping
  useEffect(() => {
    if (status !== 'active') return;
    
    const interval = setInterval(() => {
      wsRef.current?.send(JSON.stringify({ type: 'ping' }));
    }, 30000);
    
    return () => clearInterval(interval);
  }, [status]);
  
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
        <span className="text-white">Shell</span>{/* i18n-ignore */}
      </nav>
      
      {/* Header */}
      <div className="flex items-center justify-between">
        <h1 className="text-2xl font-bold flex items-center gap-2">
          <Monitor className="size-6" aria-hidden="true" />{t("nodeTools.shellPage.title", { node: nodeName || nodeId })}
        </h1>
        
        <div className="flex items-center gap-4">
          {/* Shell Type Selector */}
          {status === 'idle' && (
            <select
              value={shellType}
              onChange={(e) => setShellType(e.target.value as any)}
              className="bg-zinc-800 border border-zinc-600 rounded px-3 py-2"
            >
              <option value="powershell">PowerShell</option>{/* i18n-ignore */}
              <option value="cmd">CMD</option>{/* i18n-ignore */}
              <option value="bash">Bash</option>{/* i18n-ignore */}
            </select>
          )}
          
          {/* Status Badge */}
          <span className={`px-3 py-1 rounded-full text-sm font-medium ${
            status === 'active' ? 'bg-green-600' :
            status === 'pending' ? 'bg-yellow-600' :
            status === 'connecting' ? 'bg-blue-600' :
            status === 'error' ? 'bg-red-600' :
            'bg-zinc-600'
          }`}>
            {status === 'active' ? <><ColorDot className="mr-1.5 bg-white" />{t("nodeTools.connected").toUpperCase()}</> :
             status === 'pending' ? <><Loader2 className="mr-1.5 inline size-4 animate-spin align-text-bottom" aria-hidden="true" />{t("nodeTools.waiting")}</> :
             status === 'connecting' ? <><Loader2 className="mr-1.5 inline size-4 animate-spin align-text-bottom" aria-hidden="true" />{t("nodeTools.connecting")}</> :
             status === 'error' ? <><XCircle className={INLINE_ICON} aria-hidden="true" />{t("common.error")}</> :
             status === 'closed' ? <><ColorDot className="mr-1.5 bg-zinc-300" />{t("nodeTools.closed")}</> :
             <><ColorDot className="mr-1.5 border border-white bg-transparent" />{t("nodeTools.ready")}</>}
          </span>
          
          {/* Command Count */}
          {status === 'active' && (
            <span className="text-muted-foreground text-sm">
              <FileText className={INLINE_ICON} aria-hidden="true" />{t("nodeTools.shellPage.commands", { count: commandCount })}
            </span>
          )}
        </div>
      </div>
      
      {/* Error Message */}
      {error && (
        <div className="bg-red-900/50 border border-red-500 rounded p-3 text-red-200">
          <AlertTriangle className={INLINE_ICON} aria-hidden="true" />{error}
        </div>
      )}
      
      {/* Controls */}
      <div className="flex gap-4">
        {status === 'idle' || status === 'error' || status === 'closed' ? (
          <button
            onClick={startSession}
            className="bg-green-600 hover:bg-green-700 px-4 py-2 rounded font-medium"
          >
            <Play className={INLINE_ICON} aria-hidden="true" />{t("nodeTools.shellPage.start")}
          </button>
        ) : (
          <button
            onClick={stopSession}
            className="bg-red-600 hover:bg-red-700 px-4 py-2 rounded font-medium"
          >
            <Square className={INLINE_ICON} aria-hidden="true" />{t("nodeTools.shellPage.stop")}
          </button>
        )}
        
        <Link
          href={`/nodes/${nodeId}`}
          className="bg-zinc-700 hover:bg-zinc-600 px-4 py-2 rounded"
        >
          ← {t("nodeTools.backToNode")}
        </Link>
      </div>
      
      {/* Terminal */}
      <div className="bg-zinc-900 rounded-lg border border-border overflow-hidden">
        <div
          ref={terminalRef}
          className="w-full"
          style={{ height: '500px', padding: '8px' }}
        />
      </div>
      
      {/* Info */}
      <div className="text-sm text-muted-foreground space-y-1">
        <p><Lightbulb className={INLINE_ICON} aria-hidden="true" />{t("nodeTools.shellPage.shellType")}: <span className="text-muted-foreground">{shellType}</span></p>
        <p><Lock className={INLINE_ICON} aria-hidden="true" />{t("nodeTools.shellPage.auditHint")}</p>
        <p><Timer className={INLINE_ICON} aria-hidden="true" />{t("nodeTools.shellPage.timeoutHint")}</p>
      </div>
    </div>
  );
}
