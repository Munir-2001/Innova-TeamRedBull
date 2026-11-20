import { useState } from "react";

import { ApiError, api, type ErrorCode } from "../api/client";
import type { AssignedUser, Lang } from "../api/types";
import { useLoad } from "../api/useLoad";
import { fill } from "../format";
import { ui, type UiKey } from "../i18n";
import { ErrorState, Loading, errorText } from "../ui/States";
import type { PageProps } from "./props";

const SUPPLIER = /^\d{8}$/;
const BUYER_CODE = /^[A-Za-z0-9]{1,20}$/;

/** One entry per line (commas and spaces split too), without duplicates. */
export function entries(text: string): string[] {
  return [...new Set(text.split(/[\s,;]+/).filter(Boolean))];
}

export function invalid(list: string[], pattern: RegExp): string[] {
  return list.filter((entry) => !pattern.test(entry));
}

export function roleLabel(role: string, lang: Lang): string {
  const key = `role_${role}` as UiKey;
  return key in ui[lang] ? ui[lang][key] : role;
}

/** The supplier accounts and buyer codes of one scoped user; the server and the agent check them again. */
function AssignmentForm({ user, lang, onSaved }: { user: AssignedUser; lang: Lang; onSaved: (saved: AssignedUser) => void }) {
  const t = ui[lang];
  const [suppliers, setSuppliers] = useState(user.suppliers.join("\n"));
  const [codes, setCodes] = useState(user.buyer_codes.join("\n"));
  const [pending, setPending] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const save = () => {
    const accounts = entries(suppliers);
    const buyerCodes = entries(codes);
    const wrong = [...invalid(accounts, SUPPLIER), ...invalid(buyerCodes, BUYER_CODE)];
    if (wrong.length) {
      setError(fill(t.notValid, { list: wrong.slice(0, 5).join(", ") }));
      return;
    }
    setPending(true);
    setError(null);
    api.assign(user.id, { suppliers: accounts, buyer_codes: buyerCodes }).then(
      (saved) => {
        setPending(false);
        onSaved(saved);
      },
      (failure: unknown) => {
        setPending(false);
        setError(errorText(failure instanceof ApiError ? failure.code : "agent_error", lang, ""));
      },
    );
  };

  return (
    <details className="assignment-edit">
      <summary>{fill(t.editAssignment, { name: user.display_name })}</summary>
      <label>
        <span>{t.suppliersField}</span>
        <textarea value={suppliers} onChange={(event) => setSuppliers(event.target.value)} />
      </label>
      <label>
        <span>{t.buyerCodesField}</span>
        <textarea value={codes} onChange={(event) => setCodes(event.target.value)} />
      </label>
      <button className="state-action" disabled={pending} onClick={save}>
        {pending ? t.saving : t.save}
      </button>
      {error && (
        <p className="inline-alert" role="alert">
          {error}
        </p>
      )}
    </details>
  );
}

/**
 * Settings (admin): the users with their roles, and the suppliers a scoped role (buyer) sees.
 * Only what the admin needs from the old settings page; thresholds and system status stay out
 * (no engine output, no planner decision).
 */
export function Settings({ me, lang, route, notify }: PageProps) {
  const t = ui[lang];
  const users = useLoad("admin-users", api.users);
  const [saved, setSaved] = useState<Record<number, AssignedUser>>({});
  const lastDay = me.last_complete_day ?? me.max_as_of;

  return (
    <div className="risk-page settings-page">
      <section className="welcome">
        <div>
          <span className="page-kicker">{t.settingsKicker}</span>
          <h1>{t.settings}</h1>
          <p>{t.settingsDescription}</p>
        </div>
      </section>
      {users.state === "loading" && <Loading lang={lang} />}
      {users.state === "error" && <ErrorState code={users.code as ErrorCode} lang={lang} lastDay={lastDay} route={route} onRetry={users.reload} />}
      {users.state === "ok" && (
        <section className="table-card">
          <div className="table-title">
            <div>
              <h2>{t.usersTitle}</h2>
              <p data-testid="scoping-state">
                {users.data.scoping ? t.scopingOn : t.scopingOff} · {fill(t.roleModel, { model: users.data.role_model })}
              </p>
            </div>
          </div>
          <div className="risk-table">
            <table className="risk-grid users-grid">
              <thead>
                <tr>
                  <th scope="col">{t.colName}</th>
                  <th scope="col">{t.colEmail}</th>
                  <th scope="col">{t.colRole}</th>
                  <th scope="col">{t.colAssigned}</th>
                </tr>
              </thead>
              <tbody>
                {users.data.users.map((listed) => {
                  const user = saved[listed.id] ?? listed;
                  return (
                    <tr key={user.id} data-user={user.id}>
                      <th scope="row">{user.display_name}</th>
                      <td>{user.email}</td>
                      <td>{roleLabel(user.role, lang)}</td>
                      <td>
                        {user.scoped ? (
                          <>
                            <span data-testid="assigned">{fill(t.assigned, { suppliers: user.suppliers.length, codes: user.buyer_codes.length })}</span>
                            <AssignmentForm
                              user={user}
                              lang={lang}
                              onSaved={(next) => {
                                setSaved((all) => ({ ...all, [next.id]: next }));
                                notify(t.assignmentSaved);
                              }}
                            />
                          </>
                        ) : (
                          t.seesAll
                        )}
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        </section>
      )}
    </div>
  );
}
