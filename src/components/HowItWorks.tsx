import { Bot, FileText, LayoutDashboard, Mic } from "lucide-react";

const steps = [
  { icon: LayoutDashboard, title: "Open your dashboard", description: "Create a workspace or sign in to open the dashboard and see your starter agent." },
  { icon: Bot, title: "Customize your agent", description: "Open Agents to set its greeting, behavior, language, and speaking speed." },
  { icon: FileText, title: "Add your documents", description: "Upload FAQs, policies, or price lists in Knowledge. Wait for the document to say Ready to use." },
  { icon: Mic, title: "Test with text or voice", description: "Choose Test agent on an agent card. Ask about an uploaded document, then try a follow-up with your microphone." },
];

export default function HowItWorks() {
  return (
    <section id="how-it-works" className="scroll-mt-20 border-t border-border bg-background py-16 sm:py-20">
      <div className="mx-auto max-w-7xl px-4 sm:px-6 lg:px-8">
        <h2 className="text-3xl font-bold tracking-tight sm:text-4xl">From sign-up to first test</h2>
        <ol className="mt-7 grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
          {steps.map(({icon: Icon, title, description}, index) => (
            <li key={title} className="rounded-xl border border-border bg-card p-5">
              <Icon className="mb-4 h-6 w-6 text-primary" aria-hidden="true" />
              <h3 className="font-semibold">{index + 1}. {title}</h3>
              <p className="mt-2 text-sm leading-relaxed text-muted-foreground">{description}</p>
            </li>
          ))}
        </ol>
        <p className="mt-5 text-sm text-muted-foreground">Once you’re happy with your agent, open Website widget in the dashboard to add it to your site.</p>
      </div>
    </section>
  );
}
