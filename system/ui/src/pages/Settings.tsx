import { useState } from "react";

import { ApiError, api, type ErrorCode } from "../api/client";
import type { AssignedUser, Lang, MeResponse } from "../api/engine";
import { useLoad } from "../api/useLoad";
import { fill } from "../format";
import { ui, type UiKey } from "../labels";
import { ErrorState, Loading, errorText } from "../ui/States";
import { ConnectionsSection } from "./Connections";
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

/** The roles the running model knows (the agent refuses any other). */
export const MODEL_ROLES: Record<"legacy" | "v2", readonly string[]> = {
  legacy: ["planner", "controller", "admin"],
  v2: ["buyer", "mrp_controller", "sales", "admin"],
};

/** Change one user's role (admin): the server writes one audit row and refuses the admin's own role. */
function RoleForm({ user, roles, lang, onSaved }: { user: AssignedUser; roles: readonly string[]; lang: Lang; onSaved: (saved: AssignedUser) => void }) {
  const t = ui[lang];
  const [role, setRole] = useState(user.role);
  const [pending, setPending] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const save = () => {
    setPending(true);
    setError(null);
    api.setRole(user.id, role).then(
      (saved) => {
        setPending(false);
        onSaved(saved);
      },
      (failure: unknown) => {
        setPending(false);
        const code = failure instanceof ApiError ? failure.code : "agent_error";
        setError(code === "changed" ? t.ownRole : errorText(code, lang, ""));
      },
    );
  };

  return (
    <div className="role-edit">
      <select aria-label={fill(t.changeRole, { name: user.display_name })} value={role} onChange={(event) => setRole(event.target.value)}>
        {roles.map((name) => (
          <option value={name} key={name}>
            {roleLabel(name, lang)}
          </option>
        ))}
      </select>
      <button className="state-action" disabled={pending || role === user.role} onClick={save}>
        {pending ? t.saving : t.saveRole}
      </button>
      {error && (
        <p className="inline-alert" role="alert">
          {error}
        </p>
      )}
    </div>
  );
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
 * Settings (admin): the users with their roles, the suppliers a scoped role (buyer) sees, and the
 * outside connections (ERP database for the export job, Gmail for the mail listener). Thresholds
 * and system status stay out (no engine output, no planner decision).
 */
export function Settings({ me, lang, route, notify }: Omit<PageProps, "me"> & { me: MeResponse }) {
  const t = ui[lang];
  const users = useLoad("admin-users", api.users);
  const [saved, setSaved] = useState<Record<number, AssignedUser>>({});
  const lastDay = me.last_complete_day ?? me.max_as_of ?? "";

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
                      <td>
                        {roleLabel(user.role, lang)}
                        <RoleForm
                          user={user}
                          roles={MODEL_ROLES[users.data.role_model]}
                          lang={lang}
                          key={`${user.id}|${user.role}`}
                          onSaved={(next) => {
                            setSaved((all) => ({ ...all, [next.id]: next }));
                            notify(t.roleSaved);
                          }}
                        />
                      </td>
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
      {/* not behind the users list: on a fresh install the first export starts here */}
      {users.state !== "loading" && <ConnectionsSection lang={lang} notify={notify} />}
    </div>
  );
}
