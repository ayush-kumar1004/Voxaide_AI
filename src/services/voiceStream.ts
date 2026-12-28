import { auth } from "@/firebase";

export type VoiceReply = {
  response: string;
  user_message: string;
  conversation_id: string;
  action_id?: string;
  sources?: Array<{ document_name: string }>;
};

export type VoiceSession = {
  finish: () => void;
  cancel: () => void;
};

type VoiceCallbacks = {
  partial?: (text: string) => void;
  transcript: (text: string) => void;
  reply: (result: VoiceReply) => void;
  done: (url: string | null, error?: string) => void;
};

export async function openVoiceStream(base: string, mic: MediaStream, thread: string | null,
                                      callbacks: VoiceCallbacks, agentId?: string): Promise<VoiceSession> {
  const user = auth.currentUser;
  if (!user || !window.AudioWorkletNode) throw new Error("Microphone streaming unavailable");
  const context = new AudioContext({ sampleRate: 16000 });
  let socket: WebSocket | undefined;
  let timer: number | undefined;
  let active = false;
  let finished = false;
  let closing = false;
  const stopGraph = () => {
    if (context.state !== "closed") void context.close().catch(() => {});
  };
  const close = () => {
    closing = true;
    window.clearTimeout(timer);
    socket?.close();
    stopGraph();
  };

  try {
    const [token] = await Promise.all([
      user.getIdToken(),
      context.audioWorklet.addModule("/voice-capture.js"),
      context.resume(),
    ]);
    const url = new URL(base + "/voice/stream");
    url.protocol = url.protocol === "https:" ? "wss:" : "ws:";
    const node = new AudioWorkletNode(context, "voxaide-pcm", { channelCount: 1, channelCountMode: "explicit" });
    const source = context.createMediaStreamSource(mic);
    const connection = new WebSocket(url);
    socket = connection;

    await new Promise<void>((resolve, reject) => {
      const finish = (audio: string | null, error?: string) => {
        if (closing) return;
        close();
        if (active) callbacks.done(audio, error);
        else reject(new Error(error || "Voice streaming unavailable"));
      };
      timer = window.setTimeout(() => finish(null, "Voice connection timed out"), 3500);
      connection.onopen = () => connection.send(JSON.stringify({
        token, rate: context.sampleRate, conversation_id: thread, agent_id: agentId,
      }));
      connection.onmessage = ({ data }) => {
        const message = JSON.parse(data);
        if (message.type === "ready") {
          window.clearTimeout(timer);
          active = true;
          node.port.onmessage = ({ data: frame }) => {
            if (closing || connection.readyState !== WebSocket.OPEN) return;
            if (connection.bufferedAmount > 256 * 1024) {
              finish(null, "Voice connection is too slow. Try again or type your question.");
              return;
            }
            connection.send(frame);
            if (frame === "end") {
              stopGraph();
              timer = window.setTimeout(() => finish(null, "Voice reply timed out."), 60000);
            }
          };
          source.connect(node);
          // The worklet has no output samples. Connecting keeps it scheduled.
          node.connect(context.destination);
          resolve();
        } else if (message.type === "partial_transcript") callbacks.partial?.(message.text);
        else if (message.type === "transcript") callbacks.transcript(message.text);
        else if (message.type === "reply") callbacks.reply(message);
        else if (message.type === "audio") finish(message.url);
        else if (message.type === "error") finish(null, message.error);
      };
      connection.onerror = connection.onclose = () => finish(null, "Voice connection closed.");
    });
    return {
      finish: () => {
        if (finished || closing) return;
        finished = true;
        source.disconnect();
        node.port.postMessage("flush");
      },
      cancel: close,
    };
  } catch (error) {
    close();
    throw error;
  }
}
