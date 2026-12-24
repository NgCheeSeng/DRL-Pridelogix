import { QueryClientProvider } from "@tanstack/react-query";
import { useEffect, useState } from "react";
import { TopNav } from "./components/TopNav";
import { resolveRoute, type AppRoute } from "./lib/routes";
import { createAppQueryClient, useRealtimeChanges } from "./lib/sync";
import { BookingPage } from "./pages/BookingPage";
import { ClientsPage } from "./pages/ClientsPage";
import { ManagerPage } from "./pages/ManagerPage";
import { SettingsPage } from "./pages/SettingsPage";

const queryClient = createAppQueryClient();

const TITLES: Record<AppRoute, string> = {
  "/": "Workspace · PrideLogix",
  "/clients": "Client Analysis · PrideLogix",
  "/settings": "Operations Settings · PrideLogix",
  "/booking": "Manual Booking · PrideLogix",
};

function AppShell() {
  const [route, setRoute] = useState<AppRoute>(() => resolveRoute(window.location.pathname));
  const changesQuery = useRealtimeChanges();

  useEffect(() => {
    const onPop = () => setRoute(resolveRoute(window.location.pathname));
    window.addEventListener("popstate", onPop);
    return () => window.removeEventListener("popstate", onPop);
  }, []);

  useEffect(() => {
    document.title = TITLES[route];
  }, [route]);

  const navigate = (next: AppRoute) => {
    if (window.location.pathname !== next) {
      window.history.pushState({}, "", next);
      window.scrollTo({ top: 0 });
    }
    setRoute(next);
  };

  const backendOffline = changesQuery.isError;
  const shared = { changes: changesQuery.data, backendOffline };

  return (
    <>
      <TopNav currentPath={route} onNavigate={navigate} {...shared} />
      {route === "/booking" ? (
        <BookingPage {...shared} />
      ) : route === "/clients" ? (
        <ClientsPage {...shared} />
      ) : route === "/settings" ? (
        <SettingsPage {...shared} />
      ) : (
        <ManagerPage {...shared} onNavigate={navigate} />
      )}
    </>
  );
}

export function App() {
  return (
    <QueryClientProvider client={queryClient}>
      <AppShell />
    </QueryClientProvider>
  );
}
