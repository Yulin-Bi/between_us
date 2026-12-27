import {
  createContext,
  Fragment,
  useContext,
  useEffect,
  useState,
  type ReactNode,
} from "react";
import { useQueryClient } from "@tanstack/react-query";
import { setSessionOwner } from "../lib/session-boundary";
import { supabase } from "../lib/client";
type Context = {
  user: string | null;
  loading: boolean;
  logout: () => Promise<void>;
};
const AppContext = createContext<Context | null>(null);
export function Provider({ children }: { children: ReactNode }) {
  const queryClient = useQueryClient();
  const [user, setUser] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);
  useEffect(() => {
    if (!supabase) {
      setLoading(false);
      return;
    }
    let alive = true;
    // INITIAL_SESSION and subsequent events come from one ordered source.
    const { data: listener } = supabase.auth.onAuthStateChange(
      (_event, session) => {
        if (!alive) return;
        const owner = session?.user.id ?? null;
        if (setSessionOwner(owner) || _event === "SIGNED_OUT") queryClient.clear();
        setUser(owner);
        setLoading(false);
      },
    );
    return () => {
      alive = false;
      listener.subscription.unsubscribe();
    };
  }, [queryClient]);
  return (
    <AppContext.Provider
      value={{
        user,
        loading,
        logout: async () => {
          if (supabase) {
            const { error } = await supabase.auth.signOut();
            if (error) throw error;
          }
          setSessionOwner(null);
          queryClient.clear();
          setUser(null);
        },
      }}
    >
      <Fragment key={user ?? "anonymous"}>{children}</Fragment>
    </AppContext.Provider>
  );
}
export function useApp() {
  const value = useContext(AppContext);
  if (!value) throw Error("Provider missing");
  return value;
}
