import {
  createContext,
  useContext,
  useEffect,
  useState,
  type ReactNode,
} from "react";
import { useQueryClient } from "@tanstack/react-query";
import { demo, supabase } from "../lib/client";
import { loadDemo, saveDemo } from "../features/demo/service";
import type { Data } from "../lib/domain";
type Context = {
  data: Data;
  update: (data: Data) => void;
  user: string | null;
  loading: boolean;
  logout: () => Promise<void>;
};
const AppContext = createContext<Context | null>(null);
export function Provider({ children }: { children: ReactNode }) {
  const queryClient = useQueryClient();
  const [data, setData] = useState<Data>(() =>
    demo ? loadDemo() : { spaces: [], notes: [], topics: [] },
  );
  const [user, setUser] = useState<string | null>(demo ? "demo" : null);
  const [loading, setLoading] = useState(!demo);
  useEffect(() => {
    if (!supabase) {
      setLoading(false);
      return;
    }
    let alive = true;
    void supabase.auth
      .getSession()
      .then(({ data }) => {
        if (alive) {
          setUser(data.session?.user.id ?? null);
          setLoading(false);
        }
      })
      .catch(() => {
        if (alive) {
          setUser(null);
          setLoading(false);
        }
      });
    const { data: listener } = supabase.auth.onAuthStateChange(
      (_event, session) => {
        if (_event === "SIGNED_OUT") queryClient.clear();
        setUser(session?.user.id ?? null);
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
        data,
        update: (next) => {
          if (!demo) throw new Error("Demo updates are disabled in live mode");
          saveDemo(next);
          setData(next);
        },
        user,
        loading,
        logout: async () => {
          if (supabase) {
            const { error } = await supabase.auth.signOut();
            if (error) throw error;
          }
          queryClient.clear();
          setUser(null);
        },
      }}
    >
      {children}
    </AppContext.Provider>
  );
}
export function useApp() {
  const value = useContext(AppContext);
  if (!value) throw Error("Provider missing");
  return value;
}
