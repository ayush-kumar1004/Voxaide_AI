import { useEffect, useState } from "react";
import { Link, NavLink, useLocation } from "react-router-dom";
import { Menu, X, Zap } from "lucide-react";
import { auth } from "@/firebase";
import { Button } from "@/components/ui/button";

const publicLinks = [
  { to: "/how-it-works", label: "How it works" },
  { to: "/pricing", label: "Pricing" },
  { to: "/contact", label: "Contact" },
];
const workspaceLinks = [
  { to: "/dashboard", label: "Dashboard" },
  { to: "/customer-chat", label: "Test agent" },
  { to: "/profile", label: "Profile" },
];
const linkStyle = ({ isActive }: { isActive: boolean }) =>
  `rounded-md px-3 py-2 text-sm font-medium hover:bg-muted ${isActive ? "text-primary" : "text-muted-foreground"}`;

export default function Navigation() {
  const [user, setUser] = useState(auth.currentUser);
  const [open, setOpen] = useState(false);
  const { pathname } = useLocation();
  useEffect(() => auth.onAuthStateChanged(setUser), []);
  useEffect(() => setOpen(false), [pathname]);

  async function logOut() {
    await auth.signOut();
    localStorage.removeItem("user");
    setOpen(false);
  }

  const links = user ? workspaceLinks : publicLinks;
  return (
    <nav aria-label="Main navigation" className="fixed inset-x-0 top-0 z-50 border-b border-border bg-background/95 backdrop-blur">
      <div className="mx-auto flex h-16 max-w-7xl items-center justify-between gap-2 px-4 sm:px-6 lg:px-8">
        <Link to="/" className="inline-flex shrink-0 items-center gap-2 font-bold text-foreground">
          <Zap className="h-6 w-6 text-primary" aria-hidden="true" /> Voxaide
        </Link>
        <div className="hidden items-center gap-1 md:flex">
          {links.map(link => <NavLink key={link.to} to={link.to} className={linkStyle}>{link.label}</NavLink>)}
        </div>
        <div className="flex items-center gap-1">
          {user ? (
            <>
              <Button asChild variant="ghost" size="sm" className="md:hidden"><Link to="/dashboard">Dashboard</Link></Button>
              <Button onClick={() => void logOut()} variant="outline" size="sm" className="hidden md:inline-flex">Sign out</Button>
            </>
          ) : (
            <>
              <Button asChild variant="ghost" size="sm"><Link to="/login">Sign in</Link></Button>
              <Button asChild size="sm" className="hidden sm:inline-flex"><Link to="/signup">Create workspace</Link></Button>
            </>
          )}
          <Button variant="ghost" size="icon" className="md:hidden" onClick={() => setOpen(current => !current)}
            aria-label={open ? "Close menu" : "Open menu"} aria-expanded={open} aria-controls="mobile-navigation">
            {open ? <X className="h-5 w-5" /> : <Menu className="h-5 w-5" />}
          </Button>
        </div>
      </div>
      {open && (
        <div id="mobile-navigation" className="grid gap-1 border-t border-border px-4 py-3 md:hidden">
          {links.map(link => <NavLink key={link.to} to={link.to} className={linkStyle} onClick={() => setOpen(false)}>{link.label}</NavLink>)}
          {user ? <Button onClick={() => void logOut()} variant="ghost" className="justify-start">Sign out</Button> :
            <Button asChild className="mt-2 justify-start"><Link to="/signup" onClick={() => setOpen(false)}>Create workspace</Link></Button>}
        </div>
      )}
    </nav>
  );
}
