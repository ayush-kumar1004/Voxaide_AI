import { useEffect, useState, type ReactNode } from "react";
import { Navigate, useLocation } from "react-router-dom";
import { auth } from "@/firebase";
import { resolveWorkspace } from "@/services/api";

type Props = { children: ReactNode | ((id: string) => ReactNode); requireAdmin?: boolean };

export default function ProtectedRoute({ children, requireAdmin = false }: Props) {
  const location = useLocation();
  const workspace = typeof children === "function";
  const [state, setState] = useState<{status: string; uid?: string; id?: string}>({status:"loading"});
  useEffect(() => {
    let version = 0;
    const unsubscribe = auth.onIdTokenChanged(async user => {
      const current = ++version;
      if (!user) return setState({status:"login"});
      setState(previous => previous.uid === user.uid ? previous : {status:workspace ? "starting" : "loading"});
      try {
        if (requireAdmin && (await user.getIdTokenResult()).claims.admin !== true) {
          if (version === current) setState({status:"denied"});
          return;
        }
        const id = workspace ? await resolveWorkspace() : "";
        if (version === current) setState({status:"ready", uid:user.uid, id});
      } catch {
        if (version === current) setState({status:"error"});
      }
    });
    return () => { version++; unsubscribe(); };
  }, [requireAdmin, workspace]);

  if (state.status === "login") return <Navigate to="/login" replace state={{ returnTo: location.pathname + location.search }} />;
  if (state.status === "denied") return <Navigate to="/" replace />;
  if (state.status === "error") return <main className="p-8">Unable to verify access. <button className="underline" onClick={() => window.location.reload()}>Retry</button></main>;
  if (state.status !== "ready") return <main role="status" className="p-8">
    {state.status === "starting" ? "Connecting to your workspace. This can take about a minute after idle." : "Checking access…"}
  </main>;
  return <div key={state.uid}>{typeof children === "function" ? children(state.id!) : children}</div>;
}
