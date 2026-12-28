import { useEffect, useState } from "react";
import { ArrowRight, Bot, MessageSquare, Volume2 } from "lucide-react";
import { Link } from "react-router-dom";
import { Button } from "@/components/ui/button";
import { auth } from "@/firebase";

const examples = [
  { label: "Services", question: "How much does a standard cleaning cost?",
    answer: "A standard cleaning costs ₹1,500 per visit." },
  { label: "Opening hours", question: "Are you open on Saturday?",
    answer: "Yes, the clinic opens at 10 AM on Saturdays." },
  { label: "Booking", question: "Can I book an appointment?",
    answer: "I can check availability. What day, time, and service would you like?" },
];

export default function Hero() {
  const [user, setUser] = useState(auth.currentUser);
  const [selected, setSelected] = useState(0);
  const example = examples[selected];
  useEffect(() => auth.onAuthStateChanged(setUser), []);
  useEffect(() => () => window.speechSynthesis?.cancel(), []);

  return (
    <section className="bg-gradient-hero">
      <div className="mx-auto grid max-w-7xl items-center gap-10 px-4 pb-14 pt-28 sm:px-6 sm:pb-20 sm:pt-32 lg:grid-cols-[1fr_0.92fr] lg:px-8 lg:pb-24">
        <div>
          <h1 className="max-w-[16ch] text-4xl font-extrabold leading-[1.08] tracking-tight sm:text-6xl">
            Set up a support agent that <span className="text-primary">knows your business</span>
          </h1>
          <p className="mt-5 max-w-xl text-base leading-relaxed text-muted-foreground sm:text-lg">
            Add your FAQs and policies, customize how your agent speaks, and try it with text or your microphone.
          </p>
          <div className="mt-7 flex flex-wrap gap-3">
            <Button asChild size="lg"><Link to={user ? "/dashboard" : "/signup"}>
              {user ? "Open dashboard" : "Create your workspace"}<ArrowRight className="ml-2 h-4 w-4" />
            </Link></Button>
            <Button asChild variant="outline" size="lg">
              {user ? <Link to="/customer-chat">Test your agent</Link> : <Link to="/login">Sign in to dashboard</Link>}
            </Button>
          </div>
        </div>
        <div className="overflow-hidden rounded-2xl border border-border bg-card shadow-large">
          <div className="flex items-center gap-3 border-b border-border px-5 py-4 sm:px-6">
            <span className="rounded-xl bg-primary/10 p-2.5 text-primary"><Bot className="h-5 w-5" /></span>
            <div>
              <h2 className="font-semibold">Sample clinic conversation</h2>
              <p className="text-xs text-muted-foreground">Fictional clinic. Pick a question to preview a reply.</p>
            </div>
          </div>
          <div className="space-y-5 p-5 sm:p-6">
            <div className="flex flex-wrap gap-2" aria-label="Sample questions">
              {examples.map((item, index) => (
                <Button key={item.label} variant={selected === index ? "secondary" : "outline"} size="sm"
                  aria-pressed={selected === index} onClick={() => {
                    window.speechSynthesis?.cancel();
                    setSelected(index);
                  }}>
                  {item.label}
                </Button>
              ))}
            </div>
            <div role="status" className="space-y-3">
              <p className="ml-auto max-w-[90%] rounded-2xl rounded-br-sm bg-primary px-4 py-3 text-sm text-primary-foreground">{example.question}</p>
              <p className="flex max-w-[94%] items-start gap-2 rounded-2xl rounded-bl-sm bg-muted px-4 py-3 text-sm">
                <MessageSquare className="mt-0.5 h-4 w-4 shrink-0 text-primary" />{example.answer}
              </p>
            </div>
            {"speechSynthesis" in window && (
              <Button variant="ghost" size="sm" onClick={() => {
                window.speechSynthesis.cancel();
                window.speechSynthesis.speak(new SpeechSynthesisUtterance(example.answer));
              }}><Volume2 className="mr-2 h-4 w-4" /> Hear sample reply</Button>
            )}
          </div>
        </div>
      </div>
    </section>
  );
}
