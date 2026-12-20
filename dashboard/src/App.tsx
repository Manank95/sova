import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { RouterProvider } from "@tanstack/react-router";
import { ApiError } from "./api/client";
import type { AppRouter } from "./router";
import { ThemeProvider } from "./theme/ThemeProvider";
import { ToastProvider, TooltipProvider } from "./ui";

export function createQueryClient(): QueryClient {
  return new QueryClient({
    defaultOptions: {
      queries: {
        staleTime: 10_000,
        // A refusal (401, 403, 404) will not change on retry; a dropped connection might.
        retry: (failures, error) => failures < 2 && !(error instanceof ApiError && error.status !== null && error.status < 500),
      },
    },
  });
}

interface AppProps {
  router: AppRouter;
  queryClient: QueryClient;
}

/** Providers in dependency order: server state, theme, tooltips, toasts, then the routes. */
export function App({ router, queryClient }: AppProps) {
  return (
    <QueryClientProvider client={queryClient}>
      <ThemeProvider>
        <TooltipProvider>
          <ToastProvider>
            <RouterProvider router={router} />
          </ToastProvider>
        </TooltipProvider>
      </ThemeProvider>
    </QueryClientProvider>
  );
}
