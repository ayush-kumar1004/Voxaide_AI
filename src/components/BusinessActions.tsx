import { useState } from "react";
import { apiBaseUrl, apiFetch } from "@/services/api";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";

const control = "min-w-0 rounded-md border border-input bg-background px-3 py-2 text-sm";
type Schemas = Record<string, string[]>;

export function LookupForm({ companyId, schemas }: { companyId: string; schemas: Schemas }) {
  const [view, setView] = useState(Object.keys(schemas)[0]);
  const [column, setColumn] = useState(schemas[view]?.[0]);
  const [value, setValue] = useState("");
  const [rows, setRows] = useState<Record<string, string>[]>([]);
  const [feedback, setFeedback] = useState("");
  const [loading, setLoading] = useState(false);
  if (!view || !schemas[view]) return null;

  return <form className="border-t pt-4 space-y-3" onSubmit={async event => {
    event.preventDefault();
    if (!value.trim() || loading) return;
    setLoading(true);
    setRows([]);
    setFeedback("");
    try {
      const result = await apiFetch(apiBaseUrl + "/api/companies/" + companyId + "/connectors/postgres/query", {
        method: "POST", headers: {"Content-Type":"application/json"},
        body: JSON.stringify({view, column, value:value.trim()}),
      });
      const response = await result.json();
      if (!result.ok) throw new Error(response.error);
      setRows(response.data);
      if (!response.data.length) setFeedback("No matching records.");
    } catch (error) {
      setFeedback(error instanceof Error ? error.message : "Lookup failed.");
    } finally { setLoading(false); }
  }}>
    <h3 className="text-sm font-semibold">Test an exact lookup</h3>
    <div className="grid gap-2 md:grid-cols-4">
      <select aria-label="Approved view" className={control} value={view} disabled={loading}
        onChange={event => { const next = event.target.value; setView(next); setColumn(schemas[next][0]); setRows([]); }}>
        {Object.keys(schemas).map(name => <option key={name}>{name}</option>)}
      </select>
      <select aria-label="Lookup column" className={control} value={column} disabled={loading}
        onChange={event => { setColumn(event.target.value); setRows([]); }}>
        {schemas[view].map(name => <option key={name}>{name}</option>)}
      </select>
      <Input aria-label="Exact value" placeholder="Exact value" value={value} maxLength={128} disabled={loading}
        onChange={event => { setValue(event.target.value); setRows([]); setFeedback(""); }}/>
      <Button disabled={loading || !value.trim()}>{loading ? "Looking up…" : "Look up record"}</Button>
    </div>
    <p role="status" className="text-sm">{feedback}</p>
    {rows.length > 0 && <div className="overflow-auto">
      <table className="w-full text-left text-sm">
        <thead><tr>{schemas[view].map(name => <th className="p-2" key={name}>{name}</th>)}</tr></thead>
        <tbody>{rows.map((row, i) => <tr className="border-t" key={i}>
          {schemas[view].map(name => <td className="p-2" key={name}>{row[name] ?? "—"}</td>)}
        </tr>)}</tbody>
      </table>
    </div>}
  </form>;
}

export function OutboundCall({ companyId, from, destinations, refresh }: {
  companyId: string; from: string; destinations: string[]; refresh: () => void
}) {
  const [to, setTo] = useState("");
  const [calling, setCalling] = useState(false);
  const [status, setStatus] = useState("");
  if (!destinations.length) return null;
  return <div className="space-y-2">
    <div className="flex flex-wrap gap-2">
      <select className={control} aria-label="Approved destination" value={to} disabled={calling}
        onChange={event => { setTo(event.target.value); setStatus(""); }}>
        <option value="">Approved destination</option>
        {destinations.map(number => <option key={number}>{number}</option>)}
      </select>
      <Button size="sm" disabled={calling || !to} onClick={async () => {
        if (!window.confirm("Place a real Twilio call from " + from + " to " + to + "? Charges may apply.")) return;
        setCalling(true);
        setStatus("");
        try {
          const result = await apiFetch(apiBaseUrl + "/api/companies/" + companyId + "/telephony/outbound", {
            method: "POST", headers: {"Content-Type":"application/json"},
            body: JSON.stringify({from, to, confirmed:true, request_id:crypto.randomUUID().replace(/-/g, "")}),
          });
          const response = await result.json();
          setStatus(result.ok ? "Call submitted to Twilio." : response.error);
          refresh();
        } catch {
          setStatus("Call status unknown. Check history before retrying.");
        } finally { setCalling(false); setTo(""); }
      }}>{calling ? "Submitting…" : "Place call"}</Button>
    </div>
    <p role="status" className="text-xs">{status}</p>
  </div>;
}
