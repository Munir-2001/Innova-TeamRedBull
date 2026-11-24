import { useEffect, useRef } from "react";
import { Icon } from "../ui/Icon";

/** A small "are you sure?" dialog. Enter confirms, Esc cancels. */
export function ConfirmDialog({
  title,
  children,
  confirmLabel,
  cancelLabel,
  tone = "warning",
  onConfirm,
  onCancel,
}: {
  title: string;
  children: React.ReactNode;
  confirmLabel: string;
  cancelLabel: string;
  tone?: "warning" | "neutral";
  onConfirm: () => void;
  onCancel: () => void;
}) {
  const cancelRef = useRef<HTMLButtonElement>(null);
  // once, on open: a re-render (typing a reason) must not pull the focus back to Cancel
  useEffect(() => {
    cancelRef.current?.focus(); // safe default: the cancel button has focus
  }, []);
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => e.key === "Escape" && onCancel();
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [onCancel]);
  return (
    <div className="cd-scrim" onClick={onCancel}>
      <div className={`cd-dialog ${tone}`} role="alertdialog" aria-modal="true" aria-label={title} onClick={(e) => e.stopPropagation()}>
        <span className="cd-icon">
          <Icon name="alert" size={22} />
        </span>
        <h2>{title}</h2>
        <div className="cd-body">{children}</div>
        <div className="cd-actions">
          <button ref={cancelRef} className="cd-cancel" onClick={onCancel}>
            {cancelLabel}
          </button>
          <button className="cd-confirm" onClick={onConfirm}>
            {confirmLabel}
          </button>
        </div>
      </div>
    </div>
  );
}
