"use client";
import { useI18n } from "@/lib/i18n-context";
import { apiClient } from "@/lib/api-client";

import { useEffect, useState, useRef, useCallback } from "react";
import { getAuthHeader } from "@/lib/auth-context";
import { useParams } from "next/navigation";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Button } from "@/components/ui/button";
import { Badge } from "@/components/ui/badge";
import { AlertTriangle, Terminal, Play, Square, Trash2 } from "lucide-react";
import { INLINE_ICON, ColorDot } from "@/components/ui/inline-icon";
import { BusyButton } from "@/components/ui/busy-button";



export default function TerminalPage() {
  const { t } = useI18n();
  const params = useParams();
  const nodeId = params.nodeId as string;
  
  const [sessionId, setSessionId] = useState<string | null>(null);
  const [shell, setShell] = useState<'powershell' | 'cmd' | 'bash'>('powershell');
  const [output, setOutput] = useState<string[]>([]);
  const [input, setInput] = useState('');
  const [connected, setConnected] = useState(false);
  const [loading, setLoading] = useState(false);
  
  const outputRef = useRef<HTMLDivElement>(null);
  const inputRef = useRef<HTMLInputElement>(null);
  const pollRef = useRef<NodeJS.Timeout | null>(null);

  // Auto-scroll output
  useEffect(() => {
    if (outputRef.current) {
      outputRef.current.scrollTop = outputRef.current.scrollHeight;
    }
  }, [output]);

  // Helper for API headers
  const getHeaders = (contentType = false): Record<string, string> => {
    const headers: Record<string, string> = {
      ...getAuthHeader()
    };
    const token = localStorage.getItem('token');
    if (token) headers['Authorization'] = `Bearer ${token}`;
    if (contentType) headers['Content-Type'] = 'application/json';
    return headers;
  };

  // Poll for output
  useEffect(() => {
    if (sessionId) {
      pollRef.current = setInterval(async () => {
        try {
          const data = await apiClient.get<{ output: string[] }>(`/terminal/session/${sessionId}/output`, { showErrorToast: false });
          if (data) {
            if (data.output && data.output.length > 0) {
              setOutput(prev => [...prev, ...data.output]);
              setConnected(true);
            }
          }
        } catch (e) {}
      }, 500);
    }
    return () => {
      if (pollRef.current) clearInterval(pollRef.current);
    };
  }, [sessionId]);

  async function startSession() {
    setLoading(true);
    setOutput([`[Starting ${shell} session...]\n`]);
    try {
      const data = await apiClient.post<{ sessionId: string }>(`/terminal/start/${nodeId}`, { shell }, { showErrorToast: false });
      if (data) {
        setSessionId(data.sessionId);
        setOutput([`[Session started: ${shell}]\n`]);
      } else {
        setOutput([`[Error: Failed to start session]\n`]);
      }
    } catch (e) {
      console.error('Failed to start session:', e);
      setOutput([`[Connection failed: ${e}]\n`]);
    }
    setLoading(false);
  }

  async function stopSession() {
    if (!sessionId) return;
    try {
      await apiClient.delete(`/terminal/session/${sessionId}`, { showErrorToast: false });
    } catch (e) {}
    setSessionId(null);
    setOutput(prev => [...prev, '\n[Session ended]\n']);
    setConnected(false);
  }

  async function sendCommand() {
    if (!sessionId || !input.trim()) return;
    
    const cmd = input.trim();
    setOutput(prev => [...prev, `\n> ${cmd}\n`]);
    setInput('');
    
    try {
      await apiClient.post(`/terminal/session/${sessionId}/input`, { command: cmd }, { showErrorToast: false });
    } catch (e) {
      setOutput(prev => [...prev, '[Error sending command]\n']);
    }
  }

  const handleKeyDown = (e: React.KeyboardEvent) => {
    if (e.key === 'Enter') {
      e.preventDefault();
      sendCommand();
    }
  };

  return (
    <main className="min-h-screen bg-background p-8">
<div className="flex items-center gap-3 mb-6">
        <Terminal className="h-8 w-8" />
        <h1 className="text-3xl font-bold">{t("nodeTools.terminalPage.title")}</h1>
        <Badge variant={connected ? 'default' : 'secondary'}>
          {connected ? <><ColorDot className="bg-green-500" />{t("nodeTools.connected")}</>
            : <><ColorDot className="bg-zinc-500" />{t("nodeTools.disconnected")}</>}
        </Badge>
      </div>

      <Card className="mb-4">
        <CardHeader className="pb-3">
          <div className="flex items-center justify-between">
            <CardTitle className="text-lg">{t("nodeTools.terminalPage.sessionControl")}</CardTitle>
            <div className="flex items-center gap-2">
              {!sessionId ? (
                <>
                  <select 
                    value={shell}
                    onChange={e => setShell(e.target.value as any)}
                    className="border rounded px-3 py-1.5 text-sm"
                  >
                    <option value="powershell">PowerShell</option>{/* i18n-ignore */}
                    <option value="cmd">CMD</option>{/* i18n-ignore */}
                    <option value="bash">Bash</option>{/* i18n-ignore */}
                  </select>
                  <BusyButton onAction={startSession} disabled={loading}>
                    <Play className="h-4 w-4 mr-1" />
                    {t("nodeTools.terminalPage.startSession")}
                  </BusyButton>
                </>
              ) : (
                <>
                  <Badge>{shell}</Badge>
                  <Button variant="destructive" onClick={stopSession}>
                    <Square className="h-4 w-4 mr-1" />
                    {t("nodeTools.stop")}
                  </Button>
                </>
              )}
              <Button 
                variant="outline" 
                size="icon"
                onClick={() => setOutput([])}
                title={t("nodeTools.terminalPage.clearOutput")}
              >
                <Trash2 className="h-4 w-4" />
              </Button>
            </div>
          </div>
        </CardHeader>
      </Card>

      {/* Terminal Output */}
      <Card className="bg-black text-green-400 font-mono">
        <CardContent className="p-0">
          <div 
            ref={outputRef}
            className="h-[500px] overflow-y-auto p-4 whitespace-pre-wrap text-sm"
            onClick={() => inputRef.current?.focus()}
          >
            {output.length === 0 ? (
              <span className="text-muted-foreground">{t("nodeTools.terminalPage.clickStart")}</span>
            ) : (
              output.map((line, i) => <span key={i}>{line}</span>)
            )}
          </div>
          
          {/* Input Line */}
          {sessionId && (
            <div className="border-t border-border p-2 flex items-center gap-2">
              <span className="text-green-400">{'>'}</span>
              <input
                ref={inputRef}
                type="text"
                value={input}
                onChange={e => setInput(e.target.value)}
                onKeyDown={handleKeyDown}
                className="flex-1 bg-transparent text-green-400 outline-none"
                placeholder={t("nodeTools.terminalPage.inputPlaceholder")}
                autoFocus
              />
            </div>
          )}
        </CardContent>
      </Card>

      <p className="text-sm text-muted-foreground mt-4">
        <AlertTriangle className={INLINE_ICON} aria-hidden="true" />{t("nodeTools.terminalPage.caution")}{" "}
        {t("nodeTools.terminalPage.agentRequirement")}
      </p>
    </main>
  );
}
