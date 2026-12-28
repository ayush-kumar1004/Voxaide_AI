import { LookupForm } from "@/components/BusinessActions";
import { apiFetch, apiBaseUrl } from "@/services/api";
import { useState, useEffect, useCallback, useRef } from "react";
import Navigation from "@/components/Navigation";
import { Link, useSearchParams } from "react-router-dom";
import { Button } from "@/components/ui/button";
import { Card } from "@/components/ui/card";
import { Badge } from "@/components/ui/badge";
import { Input } from "@/components/ui/input";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";
import {
  Upload,
  FileText,
  BarChart3,
  MessageSquare,
  Users,
  Settings,
  Trash2,
  Search,
  RefreshCw,
  CheckCircle2,
  AlertCircle,
  Building2,
  FileSpreadsheet,
  Calendar,
  Bot,
  Send,
  Sparkles,
  Clock,
  ShieldAlert,
  Database,
  Link2,
  ShieldCheck,
  Check,
  Code,
  Copy,
  CheckCheck,
  Play,
  Volume2,
  VolumeX,
  Mic,
  MicOff,
  Zap,
  Crown,
  ArrowRight
} from "lucide-react";
import { useToast } from "@/hooks/use-toast";

interface KnowledgeDoc {
  id: string;
  company_id: string;
  filename: string;
  file_type: string;
  status: string;
  chunk_count: number;
  uploaded_at: string;
  metadata?: Record<string, unknown>;
}

interface AppointmentItem {
  id: string;
  company_id: string;
  customer_name: string;
  customer_phone: string;
  service: string;
  start_time: string;
  end_time: string;
  timezone: string;
  updated_at: string;
  status: string;
  notes?: string;
}

interface ConversationItem {
  id: string;
  company_id: string;
  customer: string;
  channel: string;
  status: string;
  query: string;
  last_message: string;
  message_count: number;
  date: string;
  duration: string;
}

interface AnalyticsData {
  total_queries: number;
  total_conversations: number;
  resolution_rate: string;
  avg_response_time: string;
  appointments_scheduled: number;
  total_appointments: number;
  total_documents: number;
  total_chunks: number;
  escalations_count: number;
  categories: Array<{ category: string; percentage: number }>;
}

interface ChatMessage {
  id: string;
  role: "user" | "assistant";
  content: string;
  sources?: Array<{ document_name: string; relevance_score: number; chunk_id: string }>;
  tools?: Array<{ name: string; result: unknown }>;
  latency_ms?: number;
}

const sections = ["overview", "agents", "knowledge", "conversations", "appointments", "widget", "connectors", "test_agent"];

const agentTestPath = (agentId: string) => "/customer-chat?agent=" + encodeURIComponent(agentId);

const Dashboard = ({ companyId }: { companyId: string }) => {
  const [params, setParams] = useSearchParams();
  const requestedSection = params.get("section") ?? "overview";
  const section = sections.includes(requestedSection) ? requestedSection : "overview";
  const showSection = (value: string) => setParams(value === "overview" ? {} : { section: value });
  // State
  const [documents, setDocuments] = useState<KnowledgeDoc[]>([]);
  const [appointments, setAppointments] = useState<AppointmentItem[]>([]);
  const [conversations, setConversations] = useState<ConversationItem[]>([]);
  const [analytics, setAnalytics] = useState<AnalyticsData | null>(null);

  const [isLoadingDocs, setIsLoadingDocs] = useState<boolean>(false);
  const [isUploading, setIsUploading] = useState<boolean>(false);
  const [searchQuery, setSearchQuery] = useState<string>("");
  const [searchResults, setSearchResults] = useState<unknown[]>([]);
  const [isSearching, setIsSearching] = useState<boolean>(false);


  // Test Agent Chat
  const [actionId, setActionId] = useState<string>();
  const chatThread = useRef<string>();
  const [chatMessages, setChatMessages] = useState<ChatMessage[]>([
    {
      id: "intro",
      role: "assistant",
      content: "Hello! I am your company's AI Customer Support Agent. You can test asking me about company policies, checking availability, or booking an appointment."
    }
  ]);
  const [chatInput, setChatInput] = useState<string>("");
  const [isChatLoading, setIsChatLoading] = useState<boolean>(false);

  const fileInputRef = useRef<HTMLInputElement | null>(null);
  const chatEndRef = useRef<HTMLDivElement | null>(null);
  const { toast } = useToast();

  // Data Loaders
  const loadDocuments = useCallback(async (targetCompany = companyId) => {
    setIsLoadingDocs(true);
    try {
      const res = await apiFetch(`${apiBaseUrl}/api/companies/${targetCompany}/knowledge/documents`);
      if (res.ok) {
        const data = await res.json();
        setDocuments(data.documents || []);
      }
    } catch (err) {
      console.error("Failed to load documents", err);
    } finally {
      setIsLoadingDocs(false);
    }
  }, [companyId]);

  const loadAppointments = useCallback(async (targetCompany = companyId) => {
    try {
      const res = await apiFetch(`${apiBaseUrl}/api/companies/${targetCompany}/appointments`);
      if (res.ok) {
        const data = await res.json();
        setAppointments(data.appointments || []);
      }
    } catch (err) {
      console.error("Failed to load appointments", err);
    }
  }, [companyId]);

  const loadConversations = useCallback(async (targetCompany = companyId) => {
    try {
      const res = await apiFetch(`${apiBaseUrl}/api/companies/${targetCompany}/conversations`);
      if (res.ok) {
        const data = await res.json();
        setConversations(data.conversations || []);
      }
    } catch (err) {
      console.error("Failed to load conversations", err);
    }
  }, [companyId]);

  const loadAnalytics = useCallback(async (targetCompany = companyId) => {
    try {
      const res = await apiFetch(`${apiBaseUrl}/api/companies/${targetCompany}/analytics`);
      if (res.ok) {
        const data = await res.json();
        setAnalytics(data);
      }
    } catch (err) {
      console.error("Failed to load analytics", err);
    }
  }, [companyId]);

  // Database Connector State
  const [dbConfig, setDbConfig] = useState({
    host: "",
    port: "5432",
    dbname: "",
    user: "",
    password: "",
    sslmode: "verify-full",
    allowed_tables: [] as string[]
  });
  const [dbStatus, setDbStatus] = useState<{ connected: boolean; message?: string; tables?: string[]; schemas?: Record<string, string[]> }>({
    connected: false
  });
  const [isTestingDb, setIsTestingDb] = useState(false);
  const [isSavingDb, setIsSavingDb] = useState(false);

  const loadDbConnector = useCallback(async (targetCompany = companyId) => {
    try {
      const res = await apiFetch(`${apiBaseUrl}/api/companies/${targetCompany}/connectors/postgres`);
      if (res.ok) {
        const data = await res.json();
        if (data.connected && data.connector) {
          setDbStatus({
            connected: true,
            schemas: data.connector.schemas,
            tables: data.connector.allowed_tables || []
          });
          setDbConfig(prev => ({
            ...prev,
            host: data.connector.host || prev.host,
            port: String(data.connector.port || prev.port),
            dbname: data.connector.dbname || prev.dbname,
            user: data.connector.user || prev.user,
            allowed_tables: data.connector.allowed_tables || prev.allowed_tables
          }));
        }
      }
    } catch (err) {
      console.warn("Could not load database connector", err);
    }
  }, [companyId]);

  const handleTestDb = async () => {
    setIsTestingDb(true);
    try {
      const res = await apiFetch(`${apiBaseUrl}/api/companies/${companyId}/connectors/postgres/test`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(dbConfig)
      });
      const data = await res.json();
      if (res.ok && data.success) {
        setDbStatus({
          ...dbStatus,
          message: data.message,
          tables: data.tables || []
        });
        toast({
          title: "Connection Successful",
          description: data.message || "Connected to PostgreSQL database!"
        });
      } else {
        toast({
          title: "Connection Failed",
          description: data.error || "Could not connect to PostgreSQL.",
          variant: "destructive"
        });
      }
    } catch (err) {
      toast({
        title: "Connection Error",
        description: "Network error testing database.",
        variant: "destructive"
      });
    } finally {
      setIsTestingDb(false);
    }
  };

  const handleSaveDb = async () => {
    setIsSavingDb(true);
    try {
      const res = await apiFetch(`${apiBaseUrl}/api/companies/${companyId}/connectors/postgres`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(dbConfig)
      });
      const data = await res.json();
      if (res.ok && data.success) {
        setDbStatus({
          connected: true,
          schemas: data.connector?.schemas,
          tables: data.connector?.allowed_tables || dbConfig.allowed_tables
        });
        setDbConfig(prev => ({ ...prev, password: "" }));
        toast({
          title: "Connector Saved",
          description: "PostgreSQL database is now active and ready for approved lookups."
        });
      } else {
        toast({
          title: "Save Failed",
          description: data.error || "Could not save database connector.",
          variant: "destructive"
        });
      }
    } catch (err) {
      toast({
        title: "Save Error",
        description: "Failed to save database configuration.",
        variant: "destructive"
      });
    } finally {
      setIsSavingDb(false);
    }
  };

  // Multi-Agent State
  const [agents, setAgents] = useState<{agent_id:string; agent_name:string; role?:string; greeting?:string; status?:string; voice_model?:string; allowed_tables?:string[];
    system_instructions?:string; personality?:string; language?:string; speech_rate?:number}[]>([]);
  const [selectedAgentId, setSelectedAgentId] = useState<string>("agent_support_01");
  const [isCreatingAgent, setIsCreatingAgent] = useState(false);
  const [editingAgentId, setEditingAgentId] = useState<string | null>(null);
  const agentForm = useRef<HTMLDivElement>(null);
  const blankAgent = {
    agent_name: "",
    role: "Inbound Sales",
    voice_model: "en-US-JennyNeural",
    greeting: "Hello! How can I help you today?",
    personality: "professional and friendly",
    language: "English",
    speech_rate: 1,
    system_instructions: "You are an AI assistant. Answer inquiries politely and accurately using company knowledge.",
    allowed_tables: ["orders", "products"]
  };
  const [newAgent, setNewAgent] = useState(blankAgent);

  // Embed Widget State
  const [widgetTheme, setWidgetTheme] = useState("#2563EB");
  const [widgetTitle, setWidgetTitle] = useState("VoxAide Support");
  const [copiedScript, setCopiedScript] = useState(false);

  const loadAgents = useCallback(async (targetCompany = companyId) => {
    try {
      const res = await apiFetch(`${apiBaseUrl}/api/agent/companies/${targetCompany}/agents`);
      if (res.ok) {
        const data = await res.json();
        setAgents(data.agents || []);
        if (data.agents && data.agents.length > 0) {
          setSelectedAgentId(current => data.agents.some((agent: {agent_id: string}) => agent.agent_id === current) ? current : data.agents[0].agent_id);
        }
      }
    } catch (err) {
      console.warn("Could not load agents", err);
    }
  }, [companyId]);

  const editAgent = (agent: typeof agents[number]) => {
    setEditingAgentId(agent.agent_id);
    setNewAgent({
      agent_name: agent.agent_name,
      role: agent.role ?? blankAgent.role,
      greeting: agent.greeting ?? blankAgent.greeting,
      personality: agent.personality ?? blankAgent.personality,
      language: agent.language ?? blankAgent.language,
      speech_rate: agent.speech_rate ?? 1,
      voice_model: agent.voice_model ?? blankAgent.voice_model,
      system_instructions: agent.system_instructions ?? "",
      allowed_tables: agent.allowed_tables ?? blankAgent.allowed_tables,
    });
    setVoiceProvider(agent.voice_model && !agent.voice_model.endsWith("Neural") ? "elevenlabs" : "edge-tts");
    setElevenLabsApiKey("");
    agentForm.current?.scrollIntoView({ behavior: "smooth", block: "start" });
  };

  const resetAgentForm = () => {
    setEditingAgentId(null);
    setNewAgent(blankAgent);
    setVoiceProvider("edge-tts");
    setElevenLabsApiKey("");
  };

  const handleSaveAgent = async () => {
    if (!newAgent.agent_name.trim()) {
      toast({ title: "Name Required", description: "Please enter an agent name.", variant: "destructive" });
      return;
    }
    setIsCreatingAgent(true);
    try {
      const agentPath = editingAgentId ? "/" + encodeURIComponent(editingAgentId) : "";
      const res = await apiFetch(`${apiBaseUrl}/api/agent/companies/${companyId}/agents${agentPath}`, {
        method: editingAgentId ? "PUT" : "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(newAgent)
      });
      const data = await res.json();
      if (res.ok && data.success) {
        toast({ title: editingAgentId ? "Agent settings saved" : "Agent created" });
        resetAgentForm();
        loadAgents(companyId);
        loadQuota(companyId);
      } else {
        toast({ title: "Error", description: data.error || "Could not save agent.", variant: "destructive" });
        if (res.status === 403) loadQuota(companyId);
      }
    } catch (err) {
      toast({ title: "Error", description: "Failed to save agent.", variant: "destructive" });
    } finally {
      setIsCreatingAgent(false);
    }
  };

  const handleDeleteAgent = async (agentId: string) => {
    try {
      const res = await apiFetch(`${apiBaseUrl}/api/agent/companies/${companyId}/agents/${agentId}`, {
        method: "DELETE",

      });
      if (res.ok) {
        toast({ title: "Agent Deleted", description: "Removed agent from workspace." });
        loadAgents(companyId);
        loadQuota(companyId);
      }
    } catch (err) {
      toast({ title: "Error", description: "Failed to delete agent.", variant: "destructive" });
    }
  };

  const safeTitle = widgetTitle.replace(/&/g, "&amp;").replace(/"/g, "&quot;").replace(/</g, "&lt;");

  const copyWidgetScript = () => {
    const scriptTag = `<script src="${apiBaseUrl}/widget.js" data-company-id="${companyId}" data-agent-id="${selectedAgentId || 'agent_support_01'}" data-theme="${widgetTheme}" data-title="${safeTitle}" async></script>`;
    navigator.clipboard.writeText(scriptTag);
    setCopiedScript(true);
    toast({ title: "Snippet Copied!", description: "Paste this code into any website before </body>." });
    setTimeout(() => setCopiedScript(false), 2500);
  };

  // Phase 3: Quota Data State
  const [quotaData, setQuotaData] = useState<{plan_name:string; quotas:Record<string, number>} | null>(null);
  const agentLimitReached = quotaData?.quotas != null &&
    quotaData.quotas.agents_used >= quotaData.quotas.max_agents;

  const loadQuota = useCallback(async (targetCompany = companyId) => {
    try {
      const res = await apiFetch(`${apiBaseUrl}/api/billing/companies/${targetCompany}/quota`);
      if (res.ok) {
        const data = await res.json();
        setQuotaData(data);
      }
    } catch (err) {
      console.warn("Could not load quota data", err);
    }
  }, [companyId]);

  // Phase 3: Custom Brand Voice Preview State
  const [voiceProvider, setVoiceProvider] = useState<"edge-tts" | "elevenlabs">("edge-tts");
  const [elevenLabsApiKey, setElevenLabsApiKey] = useState<string>("");
  const [isPreviewLoading, setIsPreviewLoading] = useState<boolean>(false);
  const [playingPreviewUrl, setPlayingPreviewUrl] = useState<string | null>(null);

  const handlePreviewVoice = async () => {
    try {
      setIsPreviewLoading(true);
      const res = await apiFetch(`${apiBaseUrl}/api/agent/companies/${companyId}/voice/preview`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          text: newAgent.greeting || "Hello! This is a preview of your AI voice agent on VoxAide.",
          voice_model: newAgent.voice_model || "en-US-JennyNeural",
          provider: voiceProvider,
          elevenlabs_api_key: elevenLabsApiKey || undefined
        })
      });

      const data = await res.json();
      if (res.ok && data.preview_url) {
        setPlayingPreviewUrl(data.preview_url);
        const audio = new Audio(data.preview_url);
        audio.playbackRate = newAgent.speech_rate;
        audio.onended = () => setPlayingPreviewUrl(null);
        audio.onerror = () => {
          setPlayingPreviewUrl(null);
          toast({ title: "Preview Error", description: "Could not stream audio sample.", variant: "destructive" });
        };
        await audio.play();
        toast({ title: "Playing Voice Preview", description: `Voice: ${data.voice_model} (${data.provider})` });
      } else {
        toast({ title: "Preview Failed", description: data.error || "Could not synthesize preview.", variant: "destructive" });
      }
    } catch (e) {
      toast({ title: "Preview Failed", description: (e instanceof Error ? e.message : "") || "Failed to reach voice engine.", variant: "destructive" });
    } finally {
      setIsPreviewLoading(false);
    }
  };

  const refreshAll = useCallback((targetCompany = companyId) => {
    loadDocuments(targetCompany);
    loadAppointments(targetCompany);
    loadConversations(targetCompany);
    loadAnalytics(targetCompany);
    loadDbConnector(targetCompany);
    loadAgents(targetCompany);
    loadQuota(targetCompany);
  }, [companyId, loadDocuments, loadAppointments, loadConversations, loadAnalytics, loadDbConnector, loadAgents, loadQuota]);

  useEffect(() => {
    refreshAll(companyId);
  }, [companyId, refreshAll]);

  useEffect(() => {
    chatEndRef.current?.scrollIntoView({ behavior: "smooth" });
  }, [chatMessages]);

  // Actions
  const handleFileUpload = async (event: React.ChangeEvent<HTMLInputElement>) => {
    const file = event.target.files?.[0];
    if (!file) return;

    const validExtensions = [".pdf", ".txt", ".docx", ".csv"];
    const isValid = validExtensions.some(ext => file.name.toLowerCase().endsWith(ext));
    if (!isValid) {
      toast({
        title: "Unsupported File Type",
        description: "Please upload a PDF, TXT, DOCX, or CSV file (<10MB).",
        variant: "destructive"
      });
      return;
    }

    setIsUploading(true);
    const formData = new FormData();
    formData.append("file", file);

    try {
      const res = await apiFetch(`${apiBaseUrl}/api/companies/${companyId}/knowledge/upload`, {
        method: "POST",
        body: formData
      });

      const data = await res.json();
      if (res.ok) {
        toast({
          title: "Document Ingested",
          description: `${file.name} is ready to use in test chat.`
        });
        loadDocuments(companyId);
        loadAnalytics(companyId);
      } else {
        toast({
          title: "Upload Failed",
          description: data.error || "Failed to process document.",
          variant: "destructive"
        });
      }
    } catch (err) {
      toast({
        title: "Upload Error",
        description: (err instanceof Error ? err.message : "") || "Could not connect to backend server.",
        variant: "destructive"
      });
    } finally {
      setIsUploading(false);
      if (fileInputRef.current) {
        fileInputRef.current.value = "";
      }
    }
  };

  const deleteFile = async (id: string, name: string) => {
    try {
      const res = await apiFetch(`${apiBaseUrl}/api/companies/${companyId}/knowledge/documents/${id}`, {
        method: "DELETE",
      });

      if (res.ok) {
        toast({
          title: "Document Removed",
          description: `Deleted ${name} and purged vector chunks.`
        });
        loadDocuments(companyId);
        loadAnalytics(companyId);
      }
    } catch (err) {
      console.error(err);
    }
  };

  const appointmentTime = (appt: AppointmentItem) => {
    try {
      return new Intl.DateTimeFormat("en-IN", {
        timeZone: appt.timezone, dateStyle: "medium", timeStyle: "short",
      }).format(new Date(appt.start_time)) + " (" + appt.timezone + ")";
    } catch {
      return appt.start_time;
    }
  };

  const cancelAppointment = async (appt: AppointmentItem) => {
    if (!window.confirm(`Cancel ${appt.service} for ${appt.customer_name} on ${appointmentTime(appt)}?`)) return;
    const apptId = appt.id;
    try {
      const res = await apiFetch(`${apiBaseUrl}/api/companies/${companyId}/appointments/${apptId}/cancel`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ reason: "Cancelled by company administrator.", expected_version: appt.updated_at })
      });

      if (res.ok) {
        toast({
          title: "Appointment Cancelled",
          description: `Slot for appointment ${apptId} has been freed.`
        });
        loadAppointments(companyId);
        loadAnalytics(companyId);
      } else {
        throw new Error("Cancellation not confirmed");
      }
    } catch {
      toast({ title: "Cancellation not confirmed", description: "Check the refreshed appointment before retrying.", variant: "destructive" });
      loadAppointments(companyId);
    }
  };

  const handleSendTestChat = async (messageText?: string, decision?: "confirm" | "decline") => {
    const textToSend = messageText || chatInput;
    if (!textToSend.trim() || isChatLoading) return;

    const userMsg: ChatMessage = {
      id: `usr_${Date.now()}`,
      role: "user",
      content: textToSend
    };

    setChatMessages(prev => [...prev, userMsg]);
    if (!messageText) setChatInput("");
    setIsChatLoading(true);

    try {
      const res = await apiFetch(`${apiBaseUrl}/api/companies/${companyId}/agent/chat`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ message: textToSend, decision, action_id: decision ? actionId : undefined, conversation_id: chatThread.current })
      });

      if (res.ok) {
        const data = await res.json();
        setActionId(data.action_id);
        chatThread.current = data.conversation_id;
        const assistantMsg: ChatMessage = {
          id: `ast_${Date.now()}`,
          role: "assistant",
          content: data.response || "Action completed.",
          sources: data.sources || [],
          tools: data.tool_calls || [],
          latency_ms: data.latency_ms
        };
        setChatMessages(prev => [...prev, assistantMsg]);
        // Refresh appointments if tool was used
        if (decision || data.tool_calls?.length) {
          loadAppointments(companyId);
          loadAnalytics(companyId);
        }
      } else {
        setActionId(undefined);
        toast({ title: "Chat request failed", description: (await res.json()).error, variant: "destructive" });
      }
    } catch (err) {
      console.error("Chat error", err);
    } finally {
      setIsChatLoading(false);
    }
  };

  const formatTimestamp = (ts?: string) => {
    if (!ts) return "Recently";
    try {
      return new Date(ts).toLocaleString();
    } catch {
      return ts;
    }
  };

  const readyAgents = agents.filter(agent => !agent.status || agent.status === "active");
  const firstAgent = readyAgents[0];
  const indexedCount = documents.filter(document => document.status === "indexed").length;
  const testPath = firstAgent ? agentTestPath(firstAgent.agent_id) : "/customer-chat";

  return (
    <div className="min-h-screen bg-background">
      <Navigation />
      <main className="mx-auto max-w-7xl px-4 pb-12 pt-24 sm:px-6 lg:px-8">
        <header className="mb-6 flex flex-wrap items-end justify-between gap-4">
          <div>
            <div className="flex flex-wrap items-center gap-3">
              <h1 className="text-3xl font-bold tracking-tight sm:text-4xl">Workspace dashboard</h1>
              {quotaData?.plan_name && <Badge variant="secondary">{quotaData.plan_name}</Badge>}
            </div>
            <p className="mt-2 text-sm text-muted-foreground">Set up your agents and manage customer conversations.</p>
          </div>
          <div className="flex items-center gap-2">
            <Button variant="ghost" size="icon" title="Refresh workspace" aria-label="Refresh workspace" onClick={() => refreshAll(companyId)}>
              <RefreshCw className={`h-4 w-4 ${isLoadingDocs ? "animate-spin" : ""}`} />
            </Button>
            <Button asChild><Link to={testPath}><Mic className="mr-2 h-4 w-4" />Test your agent</Link></Button>
          </div>
        </header>
        <Tabs value={section} onValueChange={showSection} className="space-y-6">
          <TabsList aria-label="Workspace sections" className="grid h-auto w-full grid-cols-2 gap-1 p-1 sm:grid-cols-4 xl:grid-cols-8 [&>button]:min-h-11 [&>button]:whitespace-normal [&>button]:px-1">
            <TabsTrigger value="overview">Overview</TabsTrigger>
            <TabsTrigger value="agents">Agents</TabsTrigger>
            <TabsTrigger value="knowledge">Knowledge</TabsTrigger>
            <TabsTrigger value="conversations">Inbox</TabsTrigger>
            <TabsTrigger value="appointments">Appointments</TabsTrigger>
            <TabsTrigger value="widget">Website widget</TabsTrigger>
            <TabsTrigger value="connectors">Database</TabsTrigger>
            <TabsTrigger value="test_agent">Diagnostics</TabsTrigger>
          </TabsList>

          <TabsContent value="overview">
            <div className="grid gap-5 lg:grid-cols-[1.55fr_1fr]">
              <section className="overflow-hidden rounded-2xl border border-border bg-card">
                <div className="border-b border-border bg-muted/35 px-5 py-5 sm:px-7">
                  <h2 className="text-xl font-semibold">Get your agent ready</h2>
                  <p className="mt-1 text-sm text-muted-foreground">Give it the information customers ask for, then try it yourself.</p>
                </div>
                <div className="divide-y divide-border">
                  <div className="flex flex-wrap items-center justify-between gap-3 px-5 py-5 sm:px-7">
                    <div className="flex min-w-0 items-start gap-3">
                      <Bot className="mt-0.5 h-5 w-5 shrink-0 text-primary" />
                      <div className="min-w-0">
                        <h3 className="font-semibold">Customize your agent</h3>
                        <p className="mt-1 break-words text-sm text-muted-foreground">{firstAgent ? `${firstAgent.agent_name} is ready to customize. Set its greeting, voice, and behavior.` : "Choose the greeting, voice, and behavior your customers will hear."}</p>
                      </div>
                    </div>
                    <Button variant="outline" onClick={() => showSection("agents")}>Manage agents</Button>
                  </div>
                  <div className="flex flex-wrap items-center justify-between gap-3 px-5 py-5 sm:px-7">
                    <div className="flex items-start gap-3">
                      <FileText className="mt-0.5 h-5 w-5 shrink-0 text-primary" />
                      <div>
                        <h3 className="font-semibold">Add business knowledge</h3>
                        <p className="mt-1 text-sm text-muted-foreground">{indexedCount ? `${indexedCount} ${indexedCount === 1 ? "document is" : "documents are"} ready for your agent to use.` : "Upload a FAQ, service guide, or price list."}</p>
                      </div>
                    </div>
                    <Button variant="outline" onClick={() => showSection("knowledge")}>{indexedCount ? "View documents" : "Add documents"}</Button>
                  </div>
                  <div className="flex flex-wrap items-center justify-between gap-3 px-5 py-5 sm:px-7">
                    <div className="flex items-start gap-3">
                      <MessageSquare className="mt-0.5 h-5 w-5 shrink-0 text-primary" />
                      <div>
                        <h3 className="font-semibold">Run a test conversation</h3>
                        <p className="mt-1 text-sm text-muted-foreground">Ask a question from your documents, then try a follow-up by voice.</p>
                      </div>
                    </div>
                    <Button asChild><Link to={testPath}>Open test chat <ArrowRight className="ml-2 h-4 w-4" /></Link></Button>
                  </div>
                </div>
              </section>
              <section className="self-start rounded-2xl border border-border bg-card p-5 sm:p-7">
                <h2 className="text-xl font-semibold">Workspace activity</h2>
                <dl className="mt-4 grid grid-cols-2 gap-3">
                  <div className="rounded-xl bg-muted/45 p-4"><dt className="text-sm text-muted-foreground">Active agents</dt><dd className="mt-1 text-2xl font-bold">{readyAgents.length}</dd></div>
                  <div className="rounded-xl bg-muted/45 p-4"><dt className="text-sm text-muted-foreground">Scheduled appointments</dt><dd className="mt-1 text-2xl font-bold">{analytics?.appointments_scheduled ?? appointments.filter(a => a.status === "scheduled").length}</dd></div>
                </dl>
                <div className="mt-5 flex flex-wrap gap-2">
                  <Button variant="outline" onClick={() => showSection("conversations")}>Open inbox</Button>
                  <Button variant="outline" onClick={() => showSection("widget")}>Website widget</Button>
                </div>
              </section>
            </div>
          </TabsContent>

            {/* Your agents Tab */}
            <TabsContent value="agents" className="space-y-6">
              <Card className="p-6">
                <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-4 mb-6 pb-6 border-b border-border">
                  <div>
                    <h2 className="text-xl font-semibold">Your agents</h2>
                    <p className="text-sm text-muted-foreground mt-1">
                      Customize each agent and test it with your workspace knowledge.
                    </p>
                  </div>
                </div>

                {/* Agent Cards Grid */}
                <div className="grid grid-cols-1 md:grid-cols-2 gap-6 mb-8">
                  {agents.map((ag) => (
                    <div
                      key={ag.agent_id}
                      className="p-5 rounded-xl border border-border bg-card shadow-soft hover:shadow-medium transition-all flex flex-col justify-between"
                    >
                      <div>
                        <div className="flex items-center justify-between mb-3">
                          <div className="flex items-center space-x-3">
                            <div className="w-10 h-10 rounded-xl bg-primary/10 flex items-center justify-center text-primary font-bold text-lg">
                              🤖
                            </div>
                            <div>
                              <div className="break-words font-bold text-foreground">{ag.agent_name}</div>
                            </div>
                          </div>
                          <Badge variant="secondary" className="bg-emerald-100 text-emerald-800 text-xs">
                            {ag.status || "active"}
                          </Badge>
                        </div>

                        <div className="space-y-2 text-xs mb-4">
                          <div>
                            <span className="font-semibold text-muted-foreground">Department / Role: </span>
                            <span className="text-foreground">{ag.role || "Customer Support"}</span>
                          </div>
                          <div>
                            <span className="font-semibold text-muted-foreground">Voice Model: </span>
                            <code className="bg-muted px-1.5 py-0.5 rounded text-foreground">{ag.voice_model || "en-US-JennyNeural"}</code>
                          </div>
                          <div>
                            <span className="font-semibold text-muted-foreground">Agent table preferences: </span>
                            <span className="text-foreground font-mono">{(ag.allowed_tables || ["orders"]).join(", ")}</span>
                          </div>
                          <div className="p-2.5 rounded-lg bg-muted/40 text-muted-foreground italic border border-border/40">
                            "{ag.greeting}"
                          </div>
                        </div>
                      </div>

                      <div className="flex flex-wrap items-center gap-2 border-t border-border pt-3">
                        {(!ag.status || ag.status === "active") && (
                          <Button asChild size="sm"><Link to={agentTestPath(ag.agent_id)}>Test agent<span className="sr-only"> {ag.agent_name}</span></Link></Button>
                        )}
                        <Button variant="outline" size="sm" onClick={() => editAgent(ag)} disabled={isCreatingAgent}>
                          Customize
                        </Button>
                        <Button
                          variant="ghost"
                          size="sm"
                          className="text-destructive hover:bg-destructive/10 text-xs h-8"
                          onClick={() => handleDeleteAgent(ag.agent_id)}
                          disabled={agents.length <= 1 || ag === agents[0] || isCreatingAgent}
                        >
                          <Trash2 className="h-3.5 w-3.5 mr-1" /> Remove
                        </Button>
                      </div>
                    </div>
                  ))}
                </div>

                {/* Create Agent Form */}
                <div ref={agentForm} className="p-6 rounded-xl bg-muted/30 border border-border scroll-mt-24">
                  <h3 className="text-base font-bold text-foreground mb-4 flex items-center">
                    <Bot className="h-4 w-4 mr-2 text-primary" /> {editingAgentId ? "Customize agent" : "Create New AI Agent"}
                  </h3>
                  <div className="grid grid-cols-1 md:grid-cols-2 gap-4 mb-4">
                    <div>
                      <label className="text-xs font-semibold text-foreground mb-1 block">Agent Name</label>
                      <Input
                        placeholder="e.g. Maya - Inbound Sales"
                        maxLength={120}
                        value={newAgent.agent_name}
                        onChange={(e) => setNewAgent({ ...newAgent, agent_name: e.target.value })}
                      />
                    </div>
                    <div>
                      <label className="text-xs font-semibold text-foreground mb-1 block">Role / Purpose</label>
                      <Input
                        placeholder="e.g. Lead Qualification & Pricing"
                        maxLength={120}
                        value={newAgent.role}
                        onChange={(e) => setNewAgent({ ...newAgent, role: e.target.value })}
                      />
                    </div>
                    <div>
                      <div className="flex items-center justify-between mb-1">
                        <label className="text-xs font-semibold text-foreground">Voice Engine & Provider</label>
                        <div className="flex gap-2">
                          <button
                            type="button"
                            onClick={() => {
                              setVoiceProvider("edge-tts");
                              setNewAgent({ ...newAgent, voice_model: "en-US-JennyNeural" });
                            }}
                            className={`text-[10px] px-2 py-0.5 rounded font-medium ${voiceProvider === 'edge-tts' ? 'bg-primary text-white' : 'bg-muted text-muted-foreground'}`}
                          >
                            Edge-TTS (Zero Cost)
                          </button>
                          <button
                            type="button"
                            onClick={() => {
                              setVoiceProvider("elevenlabs");
                              setNewAgent({ ...newAgent, voice_model: "21m00Tcm4TlvDq8ikWAM" });
                            }}
                            className={`text-[10px] px-2 py-0.5 rounded font-medium ${voiceProvider === 'elevenlabs' ? 'bg-primary text-white' : 'bg-muted text-muted-foreground'}`}
                          >
                            ElevenLabs (Cloning)
                          </button>
                        </div>
                      </div>

                      {voiceProvider === "edge-tts" ? (
                        <div className="flex flex-col sm:flex-row gap-y-2 gap-2">
                          <select
                            aria-label="Voice model"
                            className="min-w-0 w-full sm:flex-1 h-9 rounded-md border border-input bg-background px-3 py-1 text-xs text-foreground shadow-sm focus:outline-none focus:ring-1 focus:ring-primary"
                            value={newAgent.voice_model}
                            onChange={(e) => setNewAgent({ ...newAgent, voice_model: e.target.value })}
                          >
                            <option value="en-US-JennyNeural">en-US-JennyNeural (US Female - Warm & Helpful)</option>
                            <option value="en-US-GuyNeural">en-US-GuyNeural (US Male - Professional & Clear)</option>
                            <option value="hi-IN-SwaraNeural">hi-IN-SwaraNeural (Indian Bilingual - Hindi & English)</option>
                            <option value="hi-IN-MadhurNeural">hi-IN-MadhurNeural (Indian Male - Hindi & English)</option>
                            <option value="en-GB-SoniaNeural">en-GB-SoniaNeural (UK British Female - Executive)</option>
                            <option value="en-IN-NeerjaNeural">en-IN-NeerjaNeural (Indian Female - Expressive)</option>
                          </select>
                          <Button
                            type="button"
                            variant="outline"
                            size="sm"
                            className="h-9 px-2.5 text-xs flex items-center gap-1"
                            onClick={handlePreviewVoice}
                            disabled={isPreviewLoading}
                            title="Listen to this voice"
                          >
                            {isPreviewLoading ? <RefreshCw className="h-3.5 w-3.5 animate-spin" /> : playingPreviewUrl ? <Volume2 className="h-3.5 w-3.5 text-primary animate-pulse" /> : <Play className="h-3.5 w-3.5" />}
                            Preview
                          </Button>
                        </div>
                      ) : (
                        <div className="space-y-2">
                          <div className="flex flex-col sm:flex-row gap-y-2 gap-2">
                            <Input
                              placeholder="ElevenLabs Voice ID (e.g. 21m00Tcm4TlvDq8ikWAM)"
                              value={newAgent.voice_model}
                              onChange={(e) => setNewAgent({ ...newAgent, voice_model: e.target.value })}
                              className="text-xs"
                            />
                            <Button
                              type="button"
                              variant="outline"
                              size="sm"
                              className="h-9 px-2.5 text-xs flex items-center gap-1"
                              onClick={handlePreviewVoice}
                              disabled={isPreviewLoading}
                              title="Listen to this cloned voice"
                            >
                              {isPreviewLoading ? <RefreshCw className="h-3.5 w-3.5 animate-spin" /> : playingPreviewUrl ? <Volume2 className="h-3.5 w-3.5 text-primary animate-pulse" /> : <Play className="h-3.5 w-3.5" />}
                              Preview
                            </Button>
                          </div>
                          <Input
                            type="password"
                            placeholder="Optional: Company ElevenLabs API Key (overrides default)"
                            value={elevenLabsApiKey}
                            onChange={(e) => setElevenLabsApiKey(e.target.value)}
                            className="text-xs"
                          />
                        </div>
                      )}
                    </div>
                    <div>
                      <label htmlFor="agent-greeting" className="text-xs font-semibold text-foreground mb-1 block">Opening greeting</label>
                      <Input
                        id="agent-greeting"
                        maxLength={500}
                        placeholder="Hello! Welcome to our sales desk. How can I help you today?"
                        value={newAgent.greeting}
                        onChange={(e) => setNewAgent({ ...newAgent, greeting: e.target.value })}
                      />
                    </div>
                    <div>
                      <label htmlFor="agent-tone" className="text-xs font-semibold text-foreground mb-1 block">Tone</label>
                      <Input id="agent-tone" maxLength={120} placeholder="Warm, direct, and reassuring"
                        value={newAgent.personality} onChange={(e) => setNewAgent({ ...newAgent, personality: e.target.value })} />
                    </div>
                    <div>
                      <label htmlFor="agent-language" className="text-xs font-semibold text-foreground mb-1 block">Preferred reply language</label>
                      <Input id="agent-language" maxLength={80} placeholder="English, Hindi, or Hinglish"
                        value={newAgent.language} onChange={(e) => setNewAgent({ ...newAgent, language: e.target.value })} />
                    </div>
                    <div className="md:col-span-2">
                      <label htmlFor="agent-speech-rate" className="text-xs font-semibold text-foreground mb-1 block">
                        Speaking speed <output htmlFor="agent-speech-rate">{newAgent.speech_rate.toFixed(2)}×</output>
                      </label>
                      <input id="agent-speech-rate" type="range" min={0.75} max={1.5} step={0.05}
                        className="w-full max-w-sm accent-primary"
                        value={newAgent.speech_rate} onChange={(e) => setNewAgent({ ...newAgent, speech_rate: Number(e.target.value) })} />
                    </div>
                  </div>
                  <div className="mb-4">
                    <label htmlFor="agent-instructions" className="text-xs font-semibold text-foreground mb-1 block">Behavior instructions</label>
                    <textarea
                      id="agent-instructions"
                      maxLength={3000}
                      rows={3}
                      className="w-full bg-background border border-border rounded-lg p-2.5 text-xs text-foreground focus:outline-none focus:ring-2 focus:ring-primary"
                      placeholder="You are an energetic sales representative. Recommend growth plans and guide visitors to schedule appointments..."
                      value={newAgent.system_instructions}
                      onChange={(e) => setNewAgent({ ...newAgent, system_instructions: e.target.value })}
                    />
                  </div>
                  <Button
                    onClick={handleSaveAgent}
                    disabled={isCreatingAgent || (!editingAgentId && agentLimitReached) || !newAgent.agent_name.trim()}
                    className="bg-primary text-white hover:bg-primary-hover shadow-soft"
                  >
                    {isCreatingAgent ? <RefreshCw className="mr-2 h-4 w-4 animate-spin" /> : <Check className="mr-2 h-4 w-4" />}
                    {editingAgentId ? "Save agent settings" : "Deploy Agent to Workspace"}
                  </Button>
                  {editingAgentId && <Button variant="ghost" onClick={resetAgentForm} disabled={isCreatingAgent}>Cancel</Button>}
                  {!editingAgentId && agentLimitReached && (
                    <p className="mt-2 text-sm text-muted-foreground">
                      Your {quotaData.plan_name} plan allows {quotaData.quotas.max_agents} {quotaData.quotas.max_agents === 1 ? "agent" : "agents"}.
                      {" "}You’ve reached that limit.
                    </p>
                  )}
                </div>
              </Card>
            </TabsContent>

            {/* Embed Widget Generator Tab */}
            <TabsContent value="widget" className="space-y-6">
              <Card className="p-6">
                <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-4 mb-6 pb-6 border-b border-border">
                  <div>
                    <h2 className="text-xl font-semibold">Embeddable Web Chat & Voice Widget</h2>
                    <p className="text-sm text-muted-foreground mt-1">
                      Add autonomous AI voice & text customer support to any website (Shopify, WordPress, Webflow, React) with one line of HTML.
                    </p>
                  </div>
                  <Button
                    onClick={copyWidgetScript}
                    className="bg-primary text-white hover:bg-primary-hover shadow-soft"
                  >
                    {copiedScript ? <CheckCheck className="mr-2 h-4 w-4" /> : <Copy className="mr-2 h-4 w-4" />}
                    {copiedScript ? "Copied Snippet!" : "Copy Embed Code"}
                  </Button>
                </div>

                <div className="grid grid-cols-1 lg:grid-cols-2 gap-8">
                  {/* Left: Customizer & Code Snippet */}
                  <div className="space-y-5">
                    <div>
                      <label className="text-xs font-semibold text-foreground mb-1 block">Active Agent to Handle Widget Calls</label>
                      <select
                        value={selectedAgentId}
                        onChange={(e) => setSelectedAgentId(e.target.value)}
                        className="w-full bg-background border border-border rounded-lg p-2.5 text-sm"
                      >
                        {agents.map(a => (
                          <option key={a.agent_id} value={a.agent_id}>
                            {a.agent_name} ({a.role || 'Support'})
                          </option>
                        ))}
                      </select>
                    </div>

                    <div className="grid grid-cols-2 gap-4">
                      <div>
                        <label className="text-xs font-semibold text-foreground mb-1 block">Widget Title</label>
                        <Input
                          value={widgetTitle}
                          onChange={(e) => setWidgetTitle(e.target.value)}
                        />
                      </div>
                      <div>
                        <label className="text-xs font-semibold text-foreground mb-1 block">Theme Hex Color</label>
                        <div className="flex items-center gap-2">
                          <input
                            type="color"
                            value={widgetTheme}
                            onChange={(e) => setWidgetTheme(e.target.value)}
                            className="h-9 w-9 rounded border border-border cursor-pointer p-0.5 bg-background"
                          />
                          <Input
                            value={widgetTheme}
                            onChange={(e) => setWidgetTheme(e.target.value)}
                          />
                        </div>
                      </div>
                    </div>

                    {/* Syntax Highlighted Snippet Box */}
                    <div>
                      <label className="text-xs font-semibold text-foreground mb-1.5 block">
                        HTML Embed Code (Paste into your website right before <code className="text-primary font-mono">&lt;/body&gt;</code>):
                      </label>
                      <div className="relative bg-muted/80 rounded-xl p-4 font-mono text-xs border border-border text-foreground overflow-x-auto">
                        <pre className="whitespace-pre-wrap leading-relaxed">
{`<!-- VoxAide Autonomous Voice & Chat Widget -->
<script
  src="${apiBaseUrl}/widget.js"
  data-company-id="${companyId}"
  data-agent-id="${selectedAgentId || 'agent_support_01'}"
  data-theme="${widgetTheme}"
  data-title="${safeTitle}"
  async>
</script>`}
                        </pre>
                      </div>
                    </div>
                  </div>

                  {/* Right: Simulated Preview */}
                  <div className="p-6 rounded-2xl bg-muted/20 border border-border flex flex-col justify-between">
                    <div className="mb-4">
                      <div className="text-xs font-bold uppercase text-muted-foreground mb-1">Live Widget Simulator</div>
                      <div className="text-sm text-foreground">How your widget looks to visitors on your website:</div>
                    </div>

                    <div className="bg-card rounded-xl border border-border shadow-soft p-5 max-w-sm mx-auto w-full">
                      <div
                        className="rounded-t-lg p-3 text-white flex items-center justify-between"
                        style={{ backgroundColor: widgetTheme }}
                      >
                        <div className="flex items-center gap-2">
                          <div className="w-6 h-6 rounded-full bg-white/20 flex items-center justify-center text-xs">🤖</div>
                          <div className="font-semibold text-xs">{widgetTitle}</div>
                        </div>
                        <span className="text-[10px] bg-white/20 px-1.5 py-0.5 rounded">Online</span>
                      </div>
                      <div className="bg-muted/30 p-3 h-32 text-xs text-muted-foreground flex items-center justify-center border-x border-border">
                        "Hello! How can I help you today? You can speak or type your question."
                      </div>
                      <div className="p-2 border border-border rounded-b-lg bg-card flex gap-1">
                        <input
                          disabled
                          placeholder="Type or speak a question..."
                          className="flex-1 bg-muted/40 rounded px-2 py-1 text-xs"
                        />
                        <button
                          className="px-2 py-1 rounded text-white text-xs font-bold"
                          style={{ backgroundColor: widgetTheme }}
                        >
                          ➤
                        </button>
                      </div>
                    </div>

                    <div className="text-center text-xs text-muted-foreground mt-4">
                      Supports Speech-to-Text & Neural Voice playback automatically.
                    </div>
                  </div>
                </div>
              </Card>
            </TabsContent>

            {/* 1. Knowledge Base Tab */}
            <TabsContent value="knowledge" className="space-y-6">
              <Card className="p-6">
                <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-4 mb-6">
                  <div>
                    <h2 className="text-xl font-semibold">Knowledge base</h2>
                    <p className="text-sm text-muted-foreground">
                      Add FAQs, policies, and service information. Supports PDF, TXT, DOCX, and CSV.
                    </p>
                  </div>
                  <div className="relative">
                    <input
                      ref={fileInputRef}
                      type="file"
                      aria-label="Choose a knowledge document"
                      accept=".pdf,.txt,.docx,.csv"
                      onChange={handleFileUpload}
                      disabled={isUploading}
                      hidden
                    />
                    <Button variant="hero" onClick={() => fileInputRef.current?.click()} disabled={isUploading}>
                      {isUploading ? (
                        <>
                          <RefreshCw className="mr-2 h-4 w-4 animate-spin" />
                          Preparing document…
                        </>
                      ) : (
                        <>
                          <Upload className="mr-2 h-4 w-4" />
                          Upload document
                        </>
                      )}
                    </Button>
                  </div>
                </div>
                {indexedCount > 0 && (
                  <Button asChild variant="outline" size="sm" className="mb-4">
                    <Link to={testPath}>Ask your agent about these documents</Link>
                  </Button>
                )}

                <div className="space-y-3">
                  {documents.length === 0 ? (
                    <div className="text-center py-12 border border-dashed border-border rounded-lg bg-muted/20">
                      <FileText className="h-10 w-10 text-muted-foreground mx-auto mb-3 opacity-40" />
                      <h3 className="font-medium text-foreground mb-1">No documents indexed yet</h3>
                      <p className="text-sm text-muted-foreground max-w-sm mx-auto mb-4">
                        Start with a short document that answers a question your customers often ask.
                      </p>
                    </div>
                  ) : (
                    documents.map((file) => (
                      <div key={file.id} className="flex items-center justify-between p-4 border border-border rounded-lg bg-card">
                        <div className="flex items-center space-x-3 min-w-0">
                          <FileText className="h-6 w-6 text-primary" />
                          <div className="min-w-0">
                            <div className="font-medium truncate">{file.filename}</div>
                            <div className="flex flex-wrap items-center gap-2 text-xs text-muted-foreground mt-0.5">
                              <Badge variant="outline" className="uppercase font-mono text-[10px]">
                                {file.file_type}
                              </Badge>
                              <span>•</span>
                              <span>Uploaded {formatTimestamp(file.uploaded_at)}</span>
                            </div>
                          </div>
                        </div>
                        <div className="flex items-center space-x-3">
                          <Badge variant="secondary" className="bg-green-100 text-green-700">
                            {file.status === "indexed" ? "Ready to use" : file.status}
                          </Badge>
                          <Button
                            variant="ghost"
                            size="sm"
                            className="text-destructive hover:bg-destructive/10"
                            aria-label={`Remove ${file.filename}`}
                            onClick={() => deleteFile(file.id, file.filename)}
                          >
                            <Trash2 className="h-4 w-4" />
                          </Button>
                        </div>
                      </div>
                    ))
                  )}
                </div>
              </Card>
            </TabsContent>

            {/* Database Connectors Tab */}
            <TabsContent value="connectors" className="space-y-6">
              <Card className="p-6">
                <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-4 mb-6 pb-6 border-b border-border">
                  <div>
                    <div className="flex items-center space-x-2">
                      <h2 className="text-xl font-semibold">PostgreSQL Database Connector</h2>
                      <Badge
                        variant={dbStatus.connected ? "secondary" : "outline"}
                        className={dbStatus.connected ? "bg-emerald-100 text-emerald-700" : "text-muted-foreground"}
                      >
                        {dbStatus.connected ? "Active & Connected" : "Not Connected"}
                      </Badge>
                    </div>
                    <p className="text-sm text-muted-foreground mt-1">
                      Owners and admins can look up exact identifiers in approved PostgreSQL views. Use a dedicated read-only role.
                    </p>
                  </div>
                  <div className="flex flex-wrap gap-2">
                    {dbStatus.connected && <Button variant="outline" disabled={isSavingDb} onClick={async () => {
                      if (!window.confirm("Disconnect the company database?")) return;
                      try {
                        const res = await apiFetch(apiBaseUrl + "/api/companies/" + companyId + "/connectors/postgres", { method: "DELETE" });
                        if (!res.ok) throw new Error();
                        setDbStatus({connected: false});
                        setDbConfig(prev => ({...prev, password: "", allowed_tables: []}));
                      } catch { toast({title: "Could not disconnect", variant: "destructive"}); }
                    }}>Disconnect</Button>}
                    <Button
                      variant="outline"
                      onClick={handleTestDb}
                      disabled={isTestingDb}
                    >
                      {isTestingDb ? (
                        <>
                          <RefreshCw className="mr-2 h-4 w-4 animate-spin" />
                          Testing...
                        </>
                      ) : (
                        <>
                          <Link2 className="mr-2 h-4 w-4" />
                          Test Connection
                        </>
                      )}
                    </Button>
                    <Button
                      className="bg-primary text-white hover:bg-primary-hover shadow-soft"
                      onClick={handleSaveDb}
                      disabled={isSavingDb}
                    >
                      {isSavingDb ? (
                        <>
                          <RefreshCw className="mr-2 h-4 w-4 animate-spin" />
                          Saving...
                        </>
                      ) : (
                        <>
                          <Check className="mr-2 h-4 w-4" />
                          Save Connector
                        </>
                      )}
                    </Button>
                  </div>
                </div>

                {/* Security Banner */}
                <div className="mb-6 p-4 rounded-xl bg-accent/5 border border-accent/20 flex items-start space-x-3 text-xs sm:text-sm text-muted-foreground">
                  <ShieldCheck className="h-5 w-5 text-accent mt-0.5 shrink-0" />
                  <div>
                    <span className="font-semibold text-foreground">Zero-Modification Security Guarantee: </span>
                    All agent database queries are strictly executed in <code className="bg-muted px-1.5 py-0.5 rounded text-foreground font-mono">READ ONLY</code> transactions with a 3-second statement timeout. The AI cannot modify, insert, or delete any customer data.
                  </div>
                </div>

                {/* Connection Form Grid */}
                <div className="grid grid-cols-1 md:grid-cols-2 gap-4 mb-6">
                  <div>
                    <label className="text-xs font-semibold text-foreground mb-1 block">Database Host</label>
                    <Input
                      placeholder="e.g. db.supabase.co or localhost"
                      value={dbConfig.host}
                      onChange={(e) => setDbConfig({ ...dbConfig, host: e.target.value })}
                    />
                  </div>
                  <div>
                    <label className="text-xs font-semibold text-foreground mb-1 block">Port</label>
                    <Input
                      placeholder="5432"
                      value={dbConfig.port}
                      onChange={(e) => setDbConfig({ ...dbConfig, port: e.target.value })}
                    />
                  </div>
                  <div>
                    <label className="text-xs font-semibold text-foreground mb-1 block">Database Name</label>
                    <Input
                      placeholder="e.g. ecommerce_db or postgres"
                      value={dbConfig.dbname}
                      onChange={(e) => setDbConfig({ ...dbConfig, dbname: e.target.value })}
                    />
                  </div>
                  <div>
                    <label className="text-xs font-semibold text-foreground mb-1 block">Database User</label>
                    <Input
                      placeholder="postgres"
                      value={dbConfig.user}
                      onChange={(e) => setDbConfig({ ...dbConfig, user: e.target.value })}
                    />
                  </div>
                  <div>
                    <label className="text-xs font-semibold text-foreground mb-1 block">Database Password</label>
                    <Input
                      type="password"
                      placeholder="••••••••••••"
                      value={dbConfig.password}
                      onChange={(e) => setDbConfig({ ...dbConfig, password: e.target.value })}
                    />
                  </div>
                  <div>
                    <label className="text-xs font-semibold text-foreground mb-1 block">SSL Mode</label>
                    <Input
                      readOnly
                      value={dbConfig.sslmode}
                    />
                  </div>
                </div>

                {dbStatus.connected && dbStatus.schemas && (
                  <LookupForm key={JSON.stringify(dbStatus.schemas)} companyId={companyId} schemas={dbStatus.schemas} />
                )}
                {/* Allowed Tables Selection */}
                <div className="pt-4 border-t border-border">
                  <div className="mb-2">
                    <label className="text-xs font-semibold text-foreground block">
                      Approved views for lookups (comma-separated)
                    </label>
                    <p className="text-xs text-muted-foreground">
                      Only server-approved columns in the selected views are available.
                    </p>
                  </div>
                  <Input
                    placeholder="order_status, product_catalog"
                    value={dbConfig.allowed_tables.join(", ")}
                    onChange={(e) => setDbConfig({
                      ...dbConfig,
                      allowed_tables: e.target.value.split(",").map(t => t.trim()).filter(Boolean)
                    })}
                    className="mb-3"
                  />

                  {/* Discovered Tables Badges */}
                  {dbStatus.tables && dbStatus.tables.length > 0 && (
                    <div>
                      <span className="text-xs text-muted-foreground block mb-1.5">
                        Verified views (click to toggle)
                      </span>
                      <div className="flex flex-wrap gap-2">
                        {dbStatus.tables.map((t) => {
                          const isSelected = dbConfig.allowed_tables.includes(t);
                          return (
                            <button
                              key={t}
                              type="button"
                              onClick={() => {
                                const newTables = isSelected
                                  ? dbConfig.allowed_tables.filter(tab => tab !== t)
                                  : [...dbConfig.allowed_tables, t];
                                setDbConfig({ ...dbConfig, allowed_tables: newTables });
                              }}
                              className={`text-xs px-2.5 py-1 rounded-md border font-mono transition-all ${
                                isSelected
                                  ? "bg-primary text-white border-primary"
                                  : "bg-muted text-muted-foreground border-border hover:text-foreground"
                              }`}
                            >
                              {isSelected ? `✓ ${t}` : `+ ${t}`}
                            </button>
                          );
                        })}
                      </div>
                    </div>
                  )}
                </div>
              </Card>
            </TabsContent>

            {/* 2. Appointments Tab */}
            <TabsContent value="appointments" className="space-y-6">
              <Card className="p-6">
                <div className="flex flex-wrap items-start justify-between gap-3 mb-6">
                  <div>
                    <h2 className="text-xl font-semibold">Scheduled Appointments</h2>
                    <p className="text-sm text-muted-foreground">
                      Confirmed appointments for <code className="font-mono text-primary break-all">{companyId}</code>.
                    </p>
                  </div>
                  <Button variant="outline" size="sm" onClick={() => loadAppointments(companyId)}>
                    <RefreshCw className="h-3.5 w-3.5 mr-1" /> Refresh
                  </Button>
                </div>

                {appointments.length === 0 ? (
                  <div className="text-center py-12 border border-dashed border-border rounded-lg bg-muted/20">
                    <Calendar className="h-10 w-10 text-muted-foreground mx-auto mb-3 opacity-40" />
                    <h3 className="font-medium">No appointments scheduled yet</h3>
                    <p className="text-sm text-muted-foreground max-w-sm mx-auto">
                      Customers can book appointments over the phone or in the chat playground.
                    </p>
                  </div>
                ) : (
                  <div className="overflow-x-auto">
                    <table className="w-full text-sm max-md:block max-md:[&_tbody]:block max-md:[&_tbody_tr]:grid max-md:[&_tbody_tr]:py-3 max-md:[&_td]:py-1 max-md:[&_td]:break-words max-md:[&_td]:min-w-0">
                      <thead className="max-md:sr-only">
                        <tr className="border-b border-border text-muted-foreground text-left">
                          <th className="py-3 font-medium">Customer</th>
                          <th className="py-3 font-medium">Contact Phone</th>
                          <th className="py-3 font-medium">Service</th>
                          <th className="py-3 font-medium">Date & Time</th>
                          <th className="py-3 font-medium">Status</th>
                          <th className="py-3 font-medium text-right">Actions</th>
                        </tr>
                      </thead>
                      <tbody>
                        {appointments.map((appt) => (
                          <tr key={appt.id} className="border-b border-border hover:bg-muted/30">
                            <td className="py-3 font-medium">{appt.customer_name}</td>
                            <td className="py-3 font-mono text-xs">{appt.customer_phone}</td>
                            <td className="py-3">{appt.service}</td>
                            <td className="py-3">
                              <div className="flex items-center gap-1">
                                <Clock className="h-3.5 w-3.5 text-muted-foreground" />
                                <span>{appointmentTime(appt)}</span>
                              </div>
                            </td>
                            <td className="py-3">
                              <Badge
                                variant="secondary"
                                className={appt.status === "scheduled" ? "bg-green-100 text-green-700" : "bg-muted text-muted-foreground"}
                              >
                                {appt.status}
                              </Badge>
                            </td>
                            <td className="py-3 text-right">
                              {appt.status === "scheduled" && (
                                <Button
                                  variant="ghost"
                                  size="sm"
                                  className="text-destructive text-xs hover:bg-destructive/10 max-md:min-h-11 max-md:w-full"
                                  onClick={() => cancelAppointment(appt)}
                                >
                                  Cancel
                                </Button>
                              )}
                            </td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>
                )}
              </Card>
            </TabsContent>

            {/* 3. Conversations Tab */}
            <TabsContent value="conversations" className="space-y-6">
              <Card className="p-6">
                <div className="flex flex-wrap items-start justify-between gap-3 mb-6">
                  <div>
                    <h2 className="text-xl font-semibold">Conversations & Caller Logs</h2>
                    <p className="text-sm text-muted-foreground">Turn-by-turn customer interaction history for <span className="break-all">{companyId}</span>.</p>
                  </div>
                  <Button variant="outline" size="sm" onClick={() => loadConversations(companyId)}>
                    <RefreshCw className="h-3.5 w-3.5 mr-1" /> Refresh
                  </Button>
                </div>

                <div className="overflow-x-auto">
                  <table className="w-full text-sm">
                    <thead>
                      <tr className="border-b border-border text-muted-foreground text-left">
                        <th className="py-3 font-medium">Customer / User</th>
                        <th className="py-3 font-medium">Channel</th>
                        <th className="py-3 font-medium">First Query</th>
                        <th className="py-3 font-medium">Status</th>
                        <th className="py-3 font-medium">Date</th>
                        <th className="py-3 font-medium">Turns</th>
                      </tr>
                    </thead>
                    <tbody>
                      {conversations.length === 0 ? (
                        <tr>
                          <td colSpan={6} className="text-center py-8 text-muted-foreground">
                            No conversations recorded yet.
                          </td>
                        </tr>
                      ) : (
                        conversations.map((conv) => (
                          <tr key={conv.id} className="border-b border-border hover:bg-muted/30">
                            <td className="py-3 font-medium">{conv.customer}</td>
                            <td className="py-3">
                              <Badge variant="outline" className="text-xs uppercase font-mono">
                                {conv.channel}
                              </Badge>
                            </td>
                            <td className="py-3 max-w-xs truncate">{conv.query}</td>
                            <td className="py-3">
                              <Badge variant="secondary" className="bg-green-100 text-green-700">
                                {conv.status}
                              </Badge>
                            </td>
                            <td className="py-3">{conv.date}</td>
                            <td className="py-3 text-muted-foreground">{conv.duration}</td>
                          </tr>
                        ))
                      )}
                    </tbody>
                  </table>
                </div>
              </Card>
            </TabsContent>

            {/* 4. Analytics Tab */}
            <TabsContent value="analytics" className="space-y-6">
              <div className="grid grid-cols-1 lg:grid-cols-2 gap-6">
                <Card className="p-6">
                  <h3 className="text-lg font-semibold mb-4">Platform Performance</h3>
                  <div className="space-y-4 text-sm">
                    <div className="flex justify-between items-center py-1 border-b border-border">
                      <span>Total Inquiries Processed</span>
                      <span className="font-semibold">{analytics?.total_queries ?? 24}</span>
                    </div>
                    <div className="flex justify-between items-center py-1 border-b border-border">
                      <span>Automated Resolution Rate</span>
                      <span className="font-semibold text-accent">{analytics?.resolution_rate ?? "94%"}</span>
                    </div>
                    <div className="flex justify-between items-center py-1 border-b border-border">
                      <span>Average Response Latency</span>
                      <span className="font-semibold text-primary">{analytics?.avg_response_time ?? "1.8s"}</span>
                    </div>
                    <div className="flex justify-between items-center py-1 border-b border-border">
                      <span>Appointments Booked via AI</span>
                      <span className="font-semibold text-green-600">{analytics?.appointments_scheduled ?? 3}</span>
                    </div>
                    <div className="flex justify-between items-center py-1">
                      <span>Escalated to Human</span>
                      <span className="font-semibold text-orange-500">{analytics?.escalations_count ?? 0}</span>
                    </div>
                  </div>
                </Card>

                <Card className="p-6">
                  <h3 className="text-lg font-semibold mb-4">Query Topics Breakdown</h3>
                  <div className="space-y-4">
                    {(analytics?.categories || [
                      { category: "Appointments & Availability", percentage: 40 },
                      { category: "Company Information & FAQs", percentage: 35 },
                      { category: "Pricing & Service Policies", percentage: 15 },
                      { category: "General Support", percentage: 10 }
                    ]).map((cat, idx) => (
                      <div key={idx}>
                        <div className="flex justify-between text-xs mb-1">
                          <span>{cat.category}</span>
                          <span className="font-semibold">{cat.percentage}%</span>
                        </div>
                        <div className="w-full bg-muted rounded-full h-2">
                          <div
                            className="bg-primary h-2 rounded-full transition-all"
                            style={{ width: `${cat.percentage}%` }}
                          />
                        </div>
                      </div>
                    ))}
                  </div>
                </Card>
              </div>
            </TabsContent>

            {/* 6. Test Agent Playground Tab */}
            <TabsContent value="test_agent" className="space-y-6">
              <Card className="p-6">
                <div className="flex flex-col sm:flex-row gap-y-2 items-center justify-between mb-4">
                  <div>
                    <h2 className="text-xl font-semibold flex items-center gap-2">
                      <Bot className="h-5 w-5 text-primary" /> Chat diagnostics
                    </h2>
                    <p className="text-sm text-muted-foreground">
                      Inspect the default agent’s sources, tools, and response time. For a voice or text walkthrough, open <Link className="text-primary underline" to={testPath}>test chat</Link>.
                    </p>
                  </div>
                  <Button variant="ghost" size="sm" disabled={isChatLoading} onClick={() => { chatThread.current = undefined; setActionId(undefined); setChatMessages([]); }}>
                    Clear Chat
                  </Button>
                </div>

                {actionId && (
                  <div className="flex flex-col sm:flex-row gap-y-2 gap-2 mb-3">
                    <Button size="sm" disabled={isChatLoading} onClick={() => handleSendTestChat("Confirm", "confirm")}>Confirm appointment change</Button>
                    <Button size="sm" variant="outline" disabled={isChatLoading} onClick={() => handleSendTestChat("Decline", "decline")}>Decline</Button>
                  </div>
                )}
                {/* Quick Prompts */}
                <div className="flex flex-wrap gap-2 mb-4">
                  <span className="text-xs text-muted-foreground self-center">Try:</span>
                  {[
                    "What are your business hours?",
                    "What services do you offer?",
                    "What is your cancellation policy?"
                  ].map((chip, idx) => (
                    <Button
                      key={idx}
                      variant="outline"
                      size="sm"
                      className="text-xs h-auto min-h-10 max-w-full whitespace-normal px-2.5 rounded-xl"
                      onClick={() => handleSendTestChat(chip)}
                      disabled={isChatLoading}
                    >
                      {chip}
                    </Button>
                  ))}
                </div>

                {/* Chat Message Box */}
                <div className="border border-border rounded-lg h-96 overflow-y-auto p-4 space-y-4 bg-muted/10 mb-4">
                  {chatMessages.map((msg) => (
                    <div
                      key={msg.id}
                      className={`flex flex-col ${msg.role === "user" ? "items-end" : "items-start"}`}
                    >
                      <div
                        className={`max-w-xl p-3.5 rounded-2xl text-sm leading-relaxed ${
                          msg.role === "user"
                            ? "bg-primary text-primary-foreground rounded-br-none"
                            : "bg-card border border-border rounded-bl-none shadow-sm"
                        }`}
                      >
                        {msg.content}
                      </div>

                      {/* Assistant Metadata: Sources & Tools */}
                      {msg.role === "assistant" && (msg.sources?.length || msg.tools?.length || msg.latency_ms) && (
                        <div className="mt-1.5 flex flex-wrap items-center gap-2 text-[11px] text-muted-foreground pl-1">
                          {msg.latency_ms && (
                            <span className="font-mono text-primary font-medium">⚡ {msg.latency_ms}ms</span>
                          )}
                          {msg.tools && msg.tools.map((t, idx) => (
                            <Badge key={idx} variant="secondary" className="text-[10px] font-mono bg-blue-100 text-blue-700">
                              Tool: {t.name}
                            </Badge>
                          ))}
                          {msg.sources && msg.sources.map((s, idx) => (
                            <Badge key={idx} variant="outline" className="text-[10px] border-primary/30">
                              Ref: {s.document_name} ({typeof s.relevance_score === 'number' ? s.relevance_score.toFixed(2) : s.relevance_score})
                            </Badge>
                          ))}
                        </div>
                      )}
                    </div>
                  ))}

                  {isChatLoading && (
                    <div className="flex items-center gap-2 text-xs text-muted-foreground pl-2">
                      <RefreshCw className="h-3.5 w-3.5 animate-spin text-primary" />
                      AI Agent is retrieving company knowledge and generating response...
                    </div>
                  )}
                  <div ref={chatEndRef} />
                </div>

                {/* Input Bar */}
                <div className="flex gap-2 [&>input]:min-w-0">
                  <Input
                    placeholder="Type a query, question about services, or ask to book an appointment..."
                    value={chatInput}
                    onChange={(e) => setChatInput(e.target.value)}
                    onKeyDown={(e) => e.key === "Enter" && !isChatLoading && handleSendTestChat()}
                    disabled={isChatLoading}
                  />
                  <Button onClick={() => handleSendTestChat()} disabled={isChatLoading || !chatInput.trim()}>
                    <Send className="h-4 w-4 mr-1" /> Send
                  </Button>
                </div>
              </Card>
            </TabsContent>
        </Tabs>
      </main>
    </div>
  );
};

export default Dashboard;
