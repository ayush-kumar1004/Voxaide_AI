import { lazy, Suspense } from "react";
import { Toaster } from "@/components/ui/toaster";
import { Toaster as Sonner } from "@/components/ui/sonner";
import { TooltipProvider } from "@/components/ui/tooltip";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { BrowserRouter, Routes, Route } from "react-router-dom";
import Home from "./pages/Home";
const CustomerChat = lazy(() => import("./pages/CustomerChat"));
const Dashboard = lazy(() => import("./pages/Dashboard"));
const Pricing = lazy(() => import("./pages/Pricing"));
const About = lazy(() => import("./pages/About"));
const Contact = lazy(() => import("./pages/Contact"));
const Login = lazy(() => import("./pages/Login"));
const Signup = lazy(() => import("./pages/Signup"));
const NotFound = lazy(() => import("./pages/NotFound"));
const Profile = lazy(() => import("./pages/Profile"));
const SuperAdmin = lazy(() => import("./pages/SuperAdmin"));
import ProtectedRoute from "./components/ProtectedRoute";

const queryClient = new QueryClient();

const App = () => (
  <QueryClientProvider client={queryClient}>
    <TooltipProvider>
      <Toaster />
      <Sonner />
      <BrowserRouter>
        <Suspense fallback={<main role="status" className="p-8">Loading...</main>}>
        <Routes>
          <Route path="/" element={<Home />} />
          <Route path="/customer-chat" element={<ProtectedRoute>{id => <CustomerChat key={id} companyId={id} />}</ProtectedRoute>} />
          <Route path="/dashboard" element={
            <ProtectedRoute>
              {id => <Dashboard key={id} companyId={id} />}
            </ProtectedRoute>
          } />
          <Route path="/super-admin" element={
            <ProtectedRoute requireAdmin>
              <SuperAdmin />
            </ProtectedRoute>
          } />
          <Route path="/pricing" element={<Pricing />} />
          <Route path="/about" element={<About />} />
          <Route path="/contact" element={<Contact />} />
          <Route path="/login" element={<Login />} />
          <Route path="/profile" element={<ProtectedRoute><Profile /></ProtectedRoute>} />
          <Route path="/signup" element={<Signup />} />
          <Route path="/demo" element={<Contact />} />
          <Route path="/how-it-works" element={<Home />} />
          <Route path="/features" element={<Home />} />
          <Route path="/terms" element={<About />} />
          <Route path="/privacy" element={<About />} />
          <Route path="/docs" element={<Home />} />
          <Route path="/help" element={<Contact />} />
          <Route path="/forgot-password" element={<Login />} />
          {/* ADD ALL CUSTOM ROUTES ABOVE THE CATCH-ALL "*" ROUTE */}
          <Route path="*" element={<NotFound />} />
        </Routes>
        </Suspense>
      </BrowserRouter>
    </TooltipProvider>
  </QueryClientProvider>
);

export default App;
