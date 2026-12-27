import { createContext, useContext, useState, type ReactNode } from "react";
import { useQueryClient } from "@tanstack/react-query";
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
  const [data, setData] = useState<Data>(() => loadDemo());
  const [user, setUser] = useState<string | null>("demo");
  const loading = false;
  return (
    <AppContext.Provider
      value={{
        data,
        update: (next) => {
          saveDemo(next);
          setData(next);
        },
        user,
        loading,
        logout: async () => {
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
