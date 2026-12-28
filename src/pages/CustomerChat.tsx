import { auth } from "@/firebase";
import { toWave } from "@/services/recording";
import { openVoiceStream, type VoiceSession } from "@/services/voiceStream";
import { apiFetch, apiBaseUrl } from "@/services/api";
import { useState, useRef, useEffect } from "react";
import { Link, useSearchParams } from "react-router-dom";
import { Button } from "@/components/ui/button";
import Navigation from "@/components/Navigation";
import { ArrowLeft, Mic, MicOff, Send, VolumeX, Volume2, RotateCcw, User, Bot } from "lucide-react";
import { useToast } from "@/hooks/use-toast";

interface Message {
  id: string;
  type: 'user' | 'bot';
  content: string;
  timestamp: Date;
  audioUrl?: string;
  sources?: string[];
  voice?: boolean;
}

interface StoredMessage {
  id: string;
  role: "assistant" | "user";
  channel: string;
  timestamp: string;
  content: string;
  sources?: { document_name: string }[];
}

const sourceNames = (sources: StoredMessage["sources"]) =>
  [...new Set((sources || []).map(source => source.document_name).filter(Boolean))];

const defaultGreeting = "Hello! I'm Voxaide, your AI support assistant. How can I help you today? You can speak to me or type your message.";
const openingMessage = (content: string): Message => ({
  id: "opening-greeting", type: "bot", content, timestamp: new Date(),
});

const ChatSession = ({ companyId, agentId }: { companyId: string; agentId?: string }) => {
  const [isRecording, setIsRecording] = useState(false);
  const [liveTranscript, setLiveTranscript] = useState("");
  const [isPlaying, setIsPlaying] = useState(false);
  const [messages, setMessages] = useState<Message[]>([openingMessage(defaultGreeting)]);
  const voiceProfile = useRef({ greeting: defaultGreeting, speechRate: 1 });
  const [agentName, setAgentName] = useState("");
  const [profileState, setProfileState] = useState(agentId ? "loading" : "ready");
  const base = apiBaseUrl + "/api/agent/companies/" + companyId;
  const key = "voxaide:chat:" + auth.currentUser?.uid + ":" + companyId + (agentId ? ":" + agentId : "");
  const thread = useRef(sessionStorage.getItem(key));
  const [isLoading, setIsLoading] = useState(!!thread.current);
  const [actionId, setActionId] = useState<string>();
  const [restoreFailed, setRestoreFailed] = useState(false);
  const questionInput = useRef<HTMLInputElement>(null);
  const audio = useRef<HTMLAudioElement | null>(null);
  const timer = useRef<number>();
  const alive = useRef(true);
  const [textInput, setTextInput] = useState("");
  const mediaRecorderRef = useRef<MediaRecorder | null>(null);
  const audioChunksRef = useRef<Blob[]>([]);
  const streaming = useRef<{ session: VoiceSession; mic: MediaStream; finish: () => void } | null>(null);
  const messageList = useRef<HTMLDivElement>(null);
  const { toast } = useToast();

  const stopPlayback = () => {
    if (audio.current) {
      audio.current.onerror = null;
      audio.current.onended = null;
      audio.current.pause();
      audio.current.removeAttribute("src");
      audio.current.load();
      audio.current = null;
    }
    window.speechSynthesis?.cancel();
    setIsPlaying(false);
  };

  useEffect(() => {
    alive.current = true;
    const controller = new AbortController();
    const profilePath = agentId ? "/profile?agent_id=" + encodeURIComponent(agentId) : "/profile";
    apiFetch(base + profilePath, { signal: controller.signal })
      .then(async response => {
        if (!response.ok) throw new Error("Agent unavailable");
        const profile = await response.json();
        if (controller.signal.aborted) return;
        const greeting = typeof profile.greeting === "string" && profile.greeting.trim() ? profile.greeting : defaultGreeting;
        const speechRate = typeof profile.speech_rate === "number" && profile.speech_rate >= 0.75 && profile.speech_rate <= 1.5
          ? profile.speech_rate : 1;
        voiceProfile.current = { greeting, speechRate };
        if (typeof profile.agent_name === "string") setAgentName(profile.agent_name);
        setProfileState("ready");
        setMessages(previous => previous.map(message => message.id === "opening-greeting" ? { ...message, content: greeting } : message));
      })
      .catch(() => { if (agentId && !controller.signal.aborted) setProfileState("error"); });
    const id = thread.current;
    if (id) {
      apiFetch(base + "/conversations/" + encodeURIComponent(id), { signal: controller.signal })
        .then(async response => {
          if (controller.signal.aborted) return;
          if (response.status === 404) {
            sessionStorage.removeItem(key);
            thread.current = null;
            return;
          }
          if (!response.ok) throw new Error();
          const data: { messages: StoredMessage[]; action_id?: string } = await response.json();
          if (!controller.signal.aborted) setActionId(data.action_id);
          if (!controller.signal.aborted) setMessages(data.messages.map(m => ({
            id: m.id, type: m.role === "user" ? "user" : "bot", content: m.content,
            timestamp: new Date(m.timestamp), sources: sourceNames(m.sources),
            voice: m.channel === "web_voice",
          })));
        })
        .catch(() => { if (!controller.signal.aborted) setRestoreFailed(true); })
        .finally(() => { if (!controller.signal.aborted) setIsLoading(false); });
    }
    return () => {
      alive.current = false;
      controller.abort();
      window.clearTimeout(timer.current);
      streaming.current?.session.cancel();
      streaming.current?.mic.getTracks().forEach(track => track.stop());
      streaming.current = null;
      const recorder = mediaRecorderRef.current;
      if (recorder) {
        recorder.onstop = null;
        recorder.stream.getTracks().forEach(t => t.stop());
      }
      stopPlayback();
    };
  }, [agentId, base, key]);

  useEffect(() => {
    const list = messageList.current;
    if (list) list.scrollTop = list.scrollHeight;
  }, [messages]);

  const sendTurn = async (input: string | Blob, decision?: "confirm" | "decline") => {
    stopPlayback();
    setIsLoading(true);
    const id = Date.now().toString();
    const voice = typeof input !== "string";
    setMessages(prev => [...prev, {
      id, type: "user", content: voice ? "Transcribing…" : input, timestamp: new Date(), voice
    }]);
    try {
      const options: RequestInit = { method: "POST" };
      if (voice) {
        const form = new FormData();
        form.append("audio", await toWave(input), "recording.wav");
        if (thread.current) form.append("conversation_id", thread.current);
        if (agentId) form.append("agent_id", agentId);
        options.body = form;
      } else {
        options.headers = { "Content-Type": "application/json" };
        options.body = JSON.stringify({
          decision, action_id: decision ? actionId : undefined,
          message: input, conversation_id: thread.current, agent_id: agentId, synthesize_audio: true,
        });
      }
      if (!alive.current) return;
      const response = await apiFetch(base + "/agent/chat", options);
      const result = await response.json();
      if (!response.ok) throw new Error(result.error || "Please try again.");
      if (!alive.current) return;
      setActionId(result.action_id);
      thread.current = result.conversation_id;
      sessionStorage.setItem(key, result.conversation_id);
      setMessages(prev => [
        ...prev.map(m => m.id === id ? { ...m, content: result.user_message } : m),
        { id: id + "-reply", type: "bot", content: result.response, timestamp: new Date(),
          audioUrl: result.audio_url, sources: sourceNames(result.sources) }
      ]);
      void playAudio(result.audio_url, result.response);
    } catch (error) {
      if (!alive.current) return;
      setMessages(prev => prev.filter(m => m.id !== id));
      if (!voice && !decision) setTextInput(input);
      if (decision) setActionId(undefined);
      toast({ title: "Message unavailable", variant: "destructive",
        description: error instanceof Error ? error.message : "Please try again." });
    } finally {
      if (alive.current) setIsLoading(false);
    }
  };

  const handleSendTextMessage = () => {
    if (!textInput.trim() || isLoading || isRecording || restoreFailed || profileState !== "ready") return;
    void sendTurn(textInput.trim());
    setTextInput("");
  };

  const startRecording = async () => {
    stopPlayback();
    setLiveTranscript("");
    setIsLoading(true);
    let stream: MediaStream | undefined;
    try {
      stream = await navigator.mediaDevices.getUserMedia({ audio: true });
      if (!alive.current) {
        stream.getTracks().forEach(t => t.stop());
        return;
      }
      const mic = stream;
      const id = crypto.randomUUID();
      let answer: string | undefined;
      try {
        const session = await openVoiceStream(base, mic, thread.current, {
          partial: text => { if (alive.current) setLiveTranscript(text); },
          transcript: text => {
            if (alive.current) setMessages(previous => previous.map(m => m.id === id ? { ...m, content: text } : m));
          },
          reply: result => {
            if (!alive.current) return;
            answer = result.response;
            setActionId(result.action_id);
            thread.current = result.conversation_id;
            sessionStorage.setItem(key, result.conversation_id);
            setMessages(previous => [...previous,
              { id: id + "-reply", type: "bot", content: result.response, timestamp: new Date(),
                sources: sourceNames(result.sources) },
            ]);
          },
          done: (url, error) => {
            window.clearTimeout(timer.current);
            mic.getTracks().forEach(track => track.stop());
            streaming.current = null;
            if (!alive.current) return;
            setIsRecording(false);
            setIsLoading(false);
            if (answer) {
              if (url) setMessages(previous => previous.map(m => m.id === id + "-reply" ? { ...m, audioUrl: url } : m));
              void playAudio(url ?? undefined, answer);
            } else if (error) {
              setMessages(previous => previous.filter(m => m.id !== id));
              toast({ title: "Voice unavailable", description: error, variant: "destructive" });
            }
          },
        }, agentId);
        if (!alive.current) {
          session.cancel();
          mic.getTracks().forEach(track => track.stop());
          return;
        }
        const finish = () => {
          window.clearTimeout(timer.current);
          setIsRecording(false);
          setIsLoading(true);
          setMessages(previous => [...previous, { id, type: "user", content: "Transcribing…", timestamp: new Date(), voice: true }]);
          session.finish();
          mic.getTracks().forEach(track => track.stop());
        };
        streaming.current = { session, mic, finish };
        timer.current = window.setTimeout(finish, 85000);
        setIsRecording(true);
        return;
      } catch {
        // The streaming handshake failed before a turn was sent. Use the original upload.
      }
      const recorder = new MediaRecorder(stream);
      mediaRecorderRef.current = recorder;
      audioChunksRef.current = [];
      recorder.ondataavailable = e => audioChunksRef.current.push(e.data);
      recorder.onstop = () => {
        window.clearTimeout(timer.current);
        recorder.stream.getTracks().forEach(t => t.stop());
        mediaRecorderRef.current = null;
        setIsRecording(false);
        if (alive.current) void sendTurn(new Blob(audioChunksRef.current, { type: recorder.mimeType }));
      };
      recorder.start();
      setIsRecording(true);
      timer.current = window.setTimeout(() => {
        if (recorder.state === "recording") recorder.stop();
      }, 89000);
    } catch {
      stream?.getTracks().forEach(t => t.stop());
      toast({ title: "Microphone unavailable", description: "Check microphone permissions or type your question.",
        variant: "destructive" });
    } finally {
      if (alive.current) setIsLoading(false);
    }
  };

  const stopRecording = () => {
    if (streaming.current) {
      streaming.current.finish();
      return;
    }
    if (mediaRecorderRef.current?.state === "recording") mediaRecorderRef.current.stop();
  };

  const speakWithBrowser = (text: string) => {
    if (!("speechSynthesis" in window)) return;
    try {
      window.speechSynthesis.cancel();
      const utterance = new SpeechSynthesisUtterance(text);
      utterance.rate = voiceProfile.current.speechRate;
      if (/[\u0900-\u097F]/.test(text)) utterance.lang = "hi-IN";
      utterance.onstart = () => setIsPlaying(true);
      utterance.onend = () => setIsPlaying(false);
      utterance.onerror = () => setIsPlaying(false);
      window.speechSynthesis.speak(utterance);
    } catch {
      setIsPlaying(false);
    }
  };

  const playAudio = async (audioUrl?: string, fallbackText?: string) => {
    stopPlayback();
    if (!audioUrl) {
      if (fallbackText) speakWithBrowser(fallbackText);
      return;
    }
    const player = new Audio(audioUrl);
    player.playbackRate = voiceProfile.current.speechRate;
    audio.current = player;
    const fallback = () => {
      if (audio.current !== player || !alive.current) return;
      audio.current = null;
      setIsPlaying(false);
      if (fallbackText) speakWithBrowser(fallbackText);
    };
    player.onended = () => setIsPlaying(false);
    player.onerror = fallback;
    setIsPlaying(true);
    await player.play().catch(fallback);
  };

  const resetSession = async () => {
    setIsLoading(true);
    stopPlayback();
    try {
      if (thread.current) {
        const result = await apiFetch(base + "/conversations/" + encodeURIComponent(thread.current),
          { method: "DELETE" });
        if (!result.ok && result.status !== 404) throw new Error();
      }
      sessionStorage.removeItem(key);
      thread.current = null;
      setRestoreFailed(false);
      setActionId(undefined);
      setTextInput("");
      setMessages([openingMessage(voiceProfile.current.greeting)]);
      toast({
        title: "Session Reset",
        description: "Started a new conversation."
      });
    } catch (error) {
      console.error('Error resetting session:', error);
      toast({
        title: "Reset Error",
        description: "Could not reset session. Please try again.",
        variant: "destructive"
      });
    } finally {
      setIsLoading(false);
    }
  };

  return (
    <div className="min-h-screen bg-background">
      <Navigation />

      <main className="pt-24 pb-8">
        <div className="max-w-4xl mx-auto px-4 sm:px-6 lg:px-8">
          <header className="mb-6 flex flex-wrap items-end justify-between gap-4">
            <div className="min-w-0">
              <Link to="/dashboard" className="mb-3 inline-flex items-center gap-2 text-sm font-medium text-primary hover:underline">
                <ArrowLeft className="h-4 w-4" /> Back to dashboard
              </Link>
              <h1 className="break-words text-3xl font-bold">{agentName ? `Test ${agentName}` : "Test your agent"}</h1>
              <p className="mt-2 text-sm text-muted-foreground">Type a question or use the microphone. Both modes share the conversation.</p>
            </div>
            <Button asChild variant="outline"><Link to="/dashboard?section=agents">Choose an agent</Link></Button>
          </header>
          {profileState === "loading" && <p className="mb-4 text-sm text-muted-foreground" role="status">Loading agent settings…</p>}
          {profileState === "error" && <p className="mb-4 text-sm text-destructive" role="alert">This agent could not be loaded. Choose an active agent from the dashboard.</p>}

          {/* Chat Container */}
          <div className="bg-card rounded-2xl shadow-large border border-border overflow-hidden">
            {restoreFailed && <div role="alert" className="p-4">Unable to load your conversation. <button className="underline" onClick={() => location.reload()}>Retry</button> or reset to start over.</div>}
            {/* Messages */}
            <div ref={messageList} role="log" aria-label="Conversation" className="h-[clamp(14rem,42dvh,24rem)] overflow-y-auto p-4 sm:p-6 space-y-4">
              {messages.map((message) => (
                <div
                  key={message.id}
                  className={`flex items-start space-x-3 ${message.type === 'user' ? 'flex-row-reverse space-x-reverse' : ''
                    }`}
                >
                  <div className={`flex-shrink-0 w-8 h-8 rounded-full flex items-center justify-center ${message.type === 'user' ? 'bg-primary' : 'bg-accent'
                    }`}>
                    {message.type === 'user' ? (
                      <User className="h-4 w-4 text-white" />
                    ) : (
                      <Bot className="h-4 w-4 text-white" />
                    )}
                  </div>
                  <div className={`flex-1 max-w-xs sm:max-w-md ${message.type === 'user' ? 'text-right' : ''
                    }`}>
                    <div className={`inline-block px-4 py-2 rounded-2xl ${message.type === 'user'
                        ? 'bg-primary text-primary-foreground'
                        : 'bg-muted text-muted-foreground'
                      }`}>
                      {message.type === "user" && message.voice && <span className="text-xs opacity-80">Voice transcript</span>}
                      <p className="text-sm whitespace-pre-wrap">{message.content}</p>
                      {!!message.sources?.length && <details className="mt-2 text-xs">
                        <summary className="cursor-pointer">Retrieved documents ({message.sources.length})</summary>
                        {message.sources.map(name => <div key={name} className="mt-1 break-all">{name}</div>)}
                      </details>}
                    </div>
                    {message.type === 'bot' && (
                      <button
                        disabled={isRecording}
                        onClick={() => isPlaying ? stopPlayback() : playAudio(message.audioUrl, message.content)}
                        className="mt-2 text-xs text-primary hover:text-primary-hover flex items-center space-x-1"
                      >
                        {isPlaying ? <VolumeX className="h-3 w-3" /> : <Volume2 className="h-3 w-3" />}
                        <span>{isPlaying ? "Stop audio" : "Play audio"}</span>
                      </button>
                    )}
                    <div className="text-xs text-muted-foreground mt-1">
                      {message.timestamp.toLocaleTimeString()}
                    </div>
                  </div>
                </div>
              ))}
              {isLoading && (
                <div className="flex items-center space-x-3">
                  <div className="w-8 h-8 rounded-full bg-accent flex items-center justify-center">
                    <Bot className="h-4 w-4 text-white" />
                  </div>
                  <div className="bg-muted rounded-2xl px-4 py-2">
                    <div className="flex space-x-1">
                      <div className="w-2 h-2 bg-muted-foreground rounded-full animate-bounce"></div>
                      <div className="w-2 h-2 bg-muted-foreground rounded-full animate-bounce" style={{ animationDelay: '0.1s' }}></div>
                      <div className="w-2 h-2 bg-muted-foreground rounded-full animate-bounce" style={{ animationDelay: '0.2s' }}></div>
                    </div>
                  </div>
                </div>
              )}
            </div>

            {/* Controls */}
            <div className="border-t border-border p-4 sm:p-6 space-y-4">
              {actionId && (
                <div className="rounded-lg border border-border bg-muted/40 p-3" aria-label="Appointment approval">
                  <p className="mb-2 text-sm">Confirming applies the change to your workspace calendar.</p>
                  <div className="flex flex-wrap gap-2">
                    <Button disabled={isLoading || isRecording || profileState !== "ready"} onClick={() => sendTurn("Confirm", "confirm")}>Confirm appointment change</Button>
                    <Button variant="outline" disabled={isLoading || isRecording || profileState !== "ready"} onClick={() => sendTurn("Decline", "decline")}>Decline</Button>
                  </div>
                </div>
              )}
              {messages.length === 1 && messages[0].id === "opening-greeting" && profileState === "ready" && (
                <div className="flex flex-wrap items-center gap-2" aria-label="Suggested questions">
                  {["What services do you offer?", "What are your opening hours?"].map(question => (
                    <Button key={question} variant="secondary" size="sm" onClick={() => {
                      setTextInput(question);
                      questionInput.current?.focus();
                    }}>{question}</Button>
                  ))}
                </div>
              )}
              {/* Text Input Row */}
              <div className="flex gap-2">
                <input
                  ref={questionInput}
                  type="text"
                  aria-label="Your question"
                  placeholder="Type a question…"
                  value={textInput}
                  onChange={(e) => setTextInput(e.target.value)}
                  onKeyDown={(e) => e.key === "Enter" && !isLoading && handleSendTextMessage()}
                  disabled={isLoading || isRecording || restoreFailed || profileState !== "ready"}
                  className="min-w-0 flex-1 bg-background border border-border rounded-lg px-4 py-2 text-sm focus:outline-none focus:ring-2 focus:ring-primary"
                />
                <Button
                  onClick={handleSendTextMessage}
                  disabled={isLoading || isRecording || restoreFailed || profileState !== "ready" || !textInput.trim()}
                  variant="hero"
                  size="sm"
                  className="px-4"
                >
                  <Send className="h-4 w-4 mr-1" /> Send
                </Button>
              </div>

              {/* Voice Controls Row */}
              <div className="flex flex-wrap items-center gap-2 sm:gap-3 pt-1">
                <Button
                  variant="outline"
                  size="icon"
                  onClick={resetSession}
                  disabled={isLoading || isRecording}
                  title="Reset Conversation"
                >
                  <RotateCcw className="h-4 w-4" />
                </Button>

                <Button
                  variant={isRecording ? "destructive" : "outline"}
                  size="lg"
                  onClick={isRecording ? stopRecording : startRecording}
                  disabled={isLoading || restoreFailed || profileState !== "ready"}
                  className="min-w-36"
                >
                  {isRecording ? (
                    <>
                      <MicOff className="mr-2 h-5 w-5 animate-pulse" />
                      Stop Recording
                    </>
                  ) : (
                    <>
                      <Mic className="mr-2 h-5 w-5 text-primary" />
                      Use microphone
                    </>
                  )}
                </Button>

                <div role="status" className="text-xs text-muted-foreground">
                  {isRecording ? (
                    <span className="text-destructive font-medium">Recording voice...</span>
                  ) : isLoading ? (
                    "Processing with AI..."
                  ) : (
                    "Allow microphone access, then speak and select Stop."
                  )}
                </div>
              </div>
              {isRecording && liveTranscript && (
                <p className="mt-3 break-words text-sm text-muted-foreground" data-testid="live-transcript">
                  {liveTranscript}
                </p>
              )}
            </div>
          </div>

          {/* Demo Notice */}
          <div className="mt-6 text-center">
            <p className="text-sm text-muted-foreground">
              Reset starts a new conversation. Previous messages remain in company history.
            </p>
          </div>
        </div>
      </main>
    </div>
  );
};

export default function CustomerChat({ companyId }: { companyId: string }) {
  const [params] = useSearchParams();
  const agentId = params.get("agent") ?? undefined;
  return <ChatSession key={agentId ?? ""} companyId={companyId} agentId={agentId} />;
}
