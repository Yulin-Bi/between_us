import {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useRef,
  useState,
  type ReactNode,
} from "react";
import { Button } from "./ui/button";
type ConfirmTone = "danger";
type Confirm = (
  message: string,
  title?: string,
  tone?: ConfirmTone,
) => Promise<boolean>;
const ConfirmationContext = createContext<Confirm | null>(null);
export function ConfirmationProvider({ children }: { children: ReactNode }) {
  const [request, setRequest] = useState<{
    message: string;
    title: string;
    tone?: ConfirmTone;
  } | null>(null);
  const resolver = useRef<((value: boolean) => void) | null>(null);
  const dialog = useRef<HTMLDialogElement>(null);
  const confirm = useCallback<Confirm>(
    (message, title = "请确认这次操作", tone) =>
      new Promise((resolve) => {
        resolver.current?.(false);
        resolver.current = resolve;
        setRequest({ message, title, tone });
      }),
    [],
  );
  const finish = useCallback((value: boolean) => {
    dialog.current?.close();
    setRequest(null);
    resolver.current?.(value);
    resolver.current = null;
  }, []);
  useEffect(() => {
    if (request && !dialog.current?.open) dialog.current?.showModal();
  }, [request]);
  useEffect(
    () => () => {
      resolver.current?.(false);
    },
    [],
  );
  return (
    <ConfirmationContext.Provider value={confirm}>
      {children}
      <dialog
        ref={dialog}
        className="native-sheet confirmation-sheet"
        aria-labelledby="confirmation-title"
        onCancel={(event) => {
          event.preventDefault();
          finish(false);
        }}
        onClick={(event) => {
          if (event.target !== event.currentTarget) return;
          const r = event.currentTarget.getBoundingClientRect();
          if (
            event.clientX < r.left ||
            event.clientX > r.right ||
            event.clientY < r.top ||
            event.clientY > r.bottom
          )
            finish(false);
        }}
      >
        <div className="form">
          <h2 id="confirmation-title">{request?.title}</h2>
          <p>{request?.message}</p>
          <div className="confirmation-actions">
            <Button
              type="button"
              variant="outline"
              onClick={() => finish(false)}
            >
              先不
            </Button>
            <Button
              type="button"
              variant={request?.tone === "danger" ? "danger" : undefined}
              onClick={() => finish(true)}
            >
              确认
            </Button>
          </div>
        </div>
      </dialog>
    </ConfirmationContext.Provider>
  );
}
export function useConfirm() {
  const confirm = useContext(ConfirmationContext);
  if (!confirm) throw Error("Confirmation provider missing");
  return confirm;
}
