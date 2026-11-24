// The chain behind every delay, in ERP terms: supplier PO line → components → stock and buffer →
// production orders → customer orders. Iadi's markup and classes; in the live app the rows come
// from the engine's links (src/api/adapt.ts): every computed date and margin carries "our
// estimate", a production order lists the customer lines it delivers to, and the parts the engine
// has no data for (stock rows, buffer, value, start, work centre, contacts) are not drawn.
import type { CustomerRow, ImpactAnalysis, Lang, PoLineRef, ProductionRow, StockRow, Text } from "../api/types";
import { dm, fmtDay, tx } from "../lib/text";
import { Icon } from "../ui/Icon";
import { Est } from "../ui/States";

const eur = (v: number, lang: Lang) => `€${Math.round(v).toLocaleString(lang === "en" ? "en-GB" : "it-IT")}`;
const days = (a: string, b: string) => Math.round((new Date(b).getTime() - new Date(a).getTime()) / 86_400_000);
const num = (v: number, lang: Lang) => v.toLocaleString(lang === "en" ? "en-GB" : "it-IT", { maximumFractionDigits: 2 });

export function ChainSteps({ steps, lang }: { steps: ImpactAnalysis["steps"]; lang: Lang }) {
  const icons = ["truck", "package", "factory", "user"];
  return (
    <ol className="chain-steps">
      {steps.map((s, i) => (
        <li key={i}>
          <span className="chain-num">
            <Icon name={icons[i] ?? "arrow"} size={15} />
          </span>
          <div>
            <small>
              {i + 1} · {tx(s.title, lang)}
            </small>
            <p>{tx(s.text, lang)}</p>
          </div>
        </li>
      ))}
    </ol>
  );
}

export function ComponentTable({ rows, lang }: { rows: PoLineRef[]; lang: Lang }) {
  const en = lang === "en";
  return (
    <div className="erp-table cols-components">
      <div className="erp-row head">
        <span>{en ? "PO line" : "Riga PO"}</span>
        <span>{en ? "Item" : "Articolo"}</span>
        <span>{en ? "Qty" : "Q.tà"}</span>
        <span>{en ? "Agreed" : "Concordata"}</span>
        <span>{en ? "Supplier's date" : "Data del fornitore"}</span>
      </div>
      {rows.map((c) => {
        const shift = days(c.agreed_date, c.new_date);
        return (
          <div className="erp-row" key={c.po_line}>
            <span>
              <strong>{c.po_line}</strong>
              <small>{c.erp_doc}</small>
            </span>
            <span>
              <strong>{c.item}</strong>
              <small>{c.description}</small>
            </span>
            <span>
              {c.qty === null ? "—" : num(c.qty, lang)} {c.uom}
            </span>
            <span>{fmtDay(c.agreed_date, lang)}</span>
            <span>
              <b className={shift > 0 ? "erp-late" : "erp-ok"}>
                {fmtDay(c.new_date, lang)}
                {shift !== 0 && ` (${shift > 0 ? "+" : ""}${shift} ${en ? "d" : "gg"})`}
              </b>
              {c.note && <small>{tx(c.note, lang)}</small>}
            </span>
          </div>
        );
      })}
    </div>
  );
}

export function StockBuffer({ stock, buffer, lang }: { stock: StockRow[]; buffer?: { before: number; after: number }; lang: Lang }) {
  const en = lang === "en";
  return (
    <div className="stock-buffer">
      <div className="sb-stock">
        <h4>
          <Icon name="package" size={14} /> {en ? "Stock on hand" : "Giacenza"}
        </h4>
        {stock.map((s) => (
          <div key={s.item} className="sb-stock-row">
            <span>
              <strong>{s.item}</strong>
              <small>
                {en ? "Warehouse" : "Magazzino"} {s.warehouse}
              </small>
            </span>
            <b>{num(s.on_hand, lang)}</b>
            <p>{tx(s.covers, lang)}</p>
          </div>
        ))}
      </div>
      {buffer && (
        <div className="sb-buffer">
          <h4>
            <Icon name="clock" size={14} /> {en ? "Production buffer" : "Buffer di produzione"}
          </h4>
          {(["before", "after"] as const).map((k) => (
            <div key={k} className="sb-buffer-row">
              <span>{k === "before" ? (en ? "As agreed" : "Come concordato") : en ? "With the delay" : "Con il ritardo"}</span>
              <em className={buffer[k] < 0 ? "neg" : buffer[k] <= 2 ? "tight" : "ok"}>{buffer[k]}</em>
            </div>
          ))}
        </div>
      )}
    </div>
  );
}

const STATUS: Record<ProductionRow["status"], { en: string; it: string }> = {
  ok: { en: "Not affected", it: "Non colpito" },
  tight: { en: "Tight", it: "Al limite" },
  late: { en: "Delayed", it: "Ritardato" },
};

/** Planned completion → our estimate of the new one (the engine's dates; the start is not exported). */
function Completion({ row, lang }: { row: ProductionRow; lang: Lang }) {
  const en = lang === "en";
  return (
    <>
      {fmtDay(row.planned_end, lang)} → {fmtDay(row.new_completion, lang)}
      <Est lang={lang} />
      <span className="sr-only">{en ? " planned end → new completion" : " fine pianificata → nuovo completamento"}</span>
    </>
  );
}

export function ProductionTable({ rows, lang }: { rows: ProductionRow[]; lang: Lang }) {
  const en = lang === "en";
  return (
    <div className="erp-table cols-production">
      <div className="erp-row head">
        <span>{en ? "Production order" : "Ordine di produzione"}</span>
        <span>{en ? "Product" : "Prodotto"}</span>
        <span>{en ? "Planned end → new" : "Fine prevista → nuova"}</span>
        <span>{en ? "Uses" : "Consuma"}</span>
        <span>{en ? "Status" : "Stato"}</span>
      </div>
      {rows.map((p) => (
        <div className="erp-row" key={p.order} data-prod-row>
          <span>
            <strong>{p.order}</strong>
            {p.workcenter && <small>{p.workcenter}</small>}
          </span>
          <span>
            <strong>{p.qty === undefined ? p.item : `${p.qty} × ${p.item}`}</strong>
            <small>{p.description}</small>
          </span>
          <span>{p.start ? fmtDay(p.start, lang) : <Completion row={p} lang={lang} />}</span>
          <span>
            <small className="erp-needs">{p.needs}</small>
          </span>
          <span>
            <b className={`erp-status ${p.status}`}>{STATUS[p.status][lang]}</b>
            <small>{tx(p.note, lang)}</small>
          </span>
        </div>
      ))}
    </div>
  );
}

export function CustomerTable({ rows, lang }: { rows: CustomerRow[]; lang: Lang }) {
  const en = lang === "en";
  const withValue = rows.some((c) => c.value_eur !== undefined);
  return (
    <div className="erp-table cols-customers">
      <div className="erp-row head">
        <span>{en ? "Customer order" : "Ordine cliente"}</span>
        <span>{en ? "Customer" : "Cliente"}</span>
        <span>{en ? "Due" : "Richiesta"}</span>
        <span>
          {en ? "Expected" : "Prevista"} <Est lang={lang} />
        </span>
        <span>{withValue ? (en ? "Value" : "Valore") : en ? "Margin" : "Margine"}</span>
      </div>
      {rows.map((c) => {
        const late = c.due && c.expected ? days(c.due, c.expected) : 0;
        return (
          <div className="erp-row" key={c.order} data-customer-line data-late={c.status === "late"}>
            <span>
              <strong>{c.order}</strong>
              <small>{c.qty === undefined ? c.item : `${c.qty} × ${c.item}`}</small>
            </span>
            <span>
              <strong>{c.customer}</strong>
              {c.account && <small>{c.account}</small>}
            </span>
            <span>{fmtDay(c.due, lang)}</span>
            <span>
              <b className={`erp-status ${c.status === "late" ? "late" : "ok"}`}>
                {c.status === "late" ? `${fmtDay(c.expected, lang)}${late > 0 ? ` (+${late} ${en ? "d" : "gg"})` : ""}` : en ? "On time" : "In tempo"}
              </b>
            </span>
            <span>
              {withValue
                ? c.value_eur === undefined
                  ? "—"
                  : eur(c.value_eur, lang)
                : c.slack === null || c.slack === undefined
                  ? "—"
                  : `${c.slack} ${en ? "d" : "gg"}`}
            </span>
          </div>
        );
      })}
    </div>
  );
}

/** The whole chain in one block: the tree, the steps in words when there are any, then the ERP tables. */
export function ImpactChain({ analysis, lang, supplier, label }: { analysis: ImpactAnalysis; lang: Lang; supplier?: string; label: string }) {
  const en = lang === "en";
  const late = analysis.customers.filter((c) => c.status === "late");
  return (
    <div className="impact-chain">
      <ImpactTree analysis={analysis} lang={lang} supplier={supplier} label={label} />
      {analysis.steps.length > 0 && <ChainSteps steps={analysis.steps} lang={lang} />}
      {(analysis.stock.length > 0 || analysis.buffer) && (
        <div className="impact-block">
          <h3>
            <span>1</span> {en ? "Stock and production buffer" : "Giacenza e buffer di produzione"}
          </h3>
          <StockBuffer stock={analysis.stock} buffer={analysis.buffer} lang={lang} />
        </div>
      )}
      <details className="impact-erp">
        <summary>
          <Icon name="database" size={13} />
          {en ? "ERP detail: PO line, production orders, customer orders" : "Dettaglio gestionale: riga PO, ordini di produzione, ordini cliente"}
          <em className={late.length ? "bad" : "good"}>
            {late.length ? (en ? `${late.length} customer lines late (shown)` : `${late.length} righe cliente in ritardo (mostrate)`) : en ? "No customer line late (shown)" : "Nessuna riga cliente in ritardo (mostrate)"}
          </em>
        </summary>
        <ComponentTable rows={analysis.components} lang={lang} />
        {analysis.production.length > 0 && <ProductionTable rows={analysis.production} lang={lang} />}
        {analysis.customers.length > 0 && <CustomerTable rows={analysis.customers} lang={lang} />}
      </details>
    </div>
  );
}

/** "Why this urgency": the engine's reason for the level, in plain words. */
export function UrgencyReason({ text, lang }: { text: Text; lang: Lang }) {
  return (
    <div className="urgency-reason">
      <Icon name="spark" size={16} />
      <div>
        <small>{lang === "en" ? "Why this urgency" : "Perché questa urgenza"}</small>
        <p>{tx(text, lang)}</p>
      </div>
    </div>
  );
}

function CustomerNode({ cust, lang }: { cust: CustomerRow; lang: Lang }) {
  const en = lang === "en";
  const shift = cust.due && cust.expected ? days(cust.due, cust.expected) : 0;
  return (
    <div className="itree-node" data-customer-node data-late={cust.status === "late"}>
      <span className="itree-node-icon cust">
        <Icon name="user" size={16} />
      </span>
      <div>
        <small>{en ? "Customer" : "Cliente"}</small>
        <strong>
          {cust.customer} · {cust.order}
        </strong>
        <span>
          {cust.status === "late"
            ? en
              ? `Delivery ${dm(cust.due)} → ${dm(cust.expected)}${shift > 0 ? ` (+${shift} days)` : ""}`
              : `Consegna ${dm(cust.due)} → ${dm(cust.expected)}${shift > 0 ? ` (+${shift} giorni)` : ""}`
            : en
              ? `Customer date ${cust.due ? dm(cust.due) : "—"} holds`
              : `Data cliente ${cust.due ? dm(cust.due) : "—"} rispettata`}
          {cust.slack !== null && cust.slack !== undefined && (
            <>
              {" · "}
              {en ? `margin ${cust.slack} d` : `margine ${cust.slack} gg`}
            </>
          )}
          <Est lang={lang} />
        </span>
      </div>
      <b className={`itree-outcome ${cust.status}`}>
        <Icon name={cust.status === "late" ? "clock" : "check"} size={12} />
        {cust.status === "late" ? (en ? "Late" : "In ritardo") : en ? "On time" : "In tempo"}
      </b>
    </div>
  );
}

/** Visual tree: one shipment card at the top, branching into one column per production order,
 *  each delivering to its customer lines (layout from the planner's sketch). */
export function ImpactTree({ analysis, lang, supplier, label }: { analysis: ImpactAnalysis; lang: Lang; supplier?: string; label: string }) {
  const en = lang === "en";
  const comps = analysis.components;
  const late = comps.filter((c) => c.new_date > c.agreed_date);
  const shown = late.length ? late : comps;
  const shift = Math.max(0, ...shown.map((c) => days(c.agreed_date, c.new_date)));
  const n = analysis.production.length;
  return (
    <div className="itree">
      <div className="itree-ship">
        <span className="itree-icon">
          <Icon name="truck" size={22} />
        </span>
        <div>
          <small>
            {en ? "Incoming shipment" : "Spedizione in arrivo"} · PO {shown.map((c) => c.po_line).join(", ")}
            {supplier ? ` · ${supplier}` : ""}
          </small>
          <strong>{shown.map((c) => `${c.qty === null ? "—" : num(c.qty, lang)} × ${c.item} ${dm(c.agreed_date)} → ${dm(c.new_date)}`).join(" · ")}</strong>
          {analysis.steps[0] && <p>{tx(analysis.steps[0].text, lang)}</p>}
        </div>
        <b className={shift > 0 ? "itree-shift late" : "itree-shift ok"}>
          {shift > 0 ? (en ? `+${shift} days shift` : `+${shift} giorni`) : en ? "Date kept" : "Data mantenuta"}
        </b>
      </div>
      <div className="itree-branch">
        <span>{en ? `branches into ${n} production order${n === 1 ? "" : "s"}` : `si dirama in ${n} ordin${n === 1 ? "e" : "i"} di produzione`}</span>
      </div>
      <ul className="itree-cols" aria-label={label} style={{ gridTemplateColumns: `repeat(${Math.max(1, Math.min(n, 3))}, minmax(0, 1fr))` }}>
        {analysis.production.map((p, i) => {
          const customers = p.customers ?? (analysis.customers[i] ? [analysis.customers[i]] : []);
          const isLate = customers.some((c) => c.status === "late");
          return (
            <li className={`itree-col s-${p.status}`} key={p.order} data-link data-late={isLate}>
              <div className="itree-alloc">
                <small>{en ? "Supply allocation" : "Allocazione fornitura"}</small>
                <b className={`erp-status ${p.status}`}>{STATUS[p.status][lang]}</b>
                <p>{tx(p.note, lang)}</p>
              </div>
              <div className="itree-node">
                <span className="itree-node-icon prod">
                  <Icon name="factory" size={16} />
                </span>
                <div>
                  <small>{en ? "Production order / product" : "Ordine di produzione / prodotto"}</small>
                  <strong>{p.order}</strong>
                  <span>
                    {p.qty === undefined ? p.item : `${p.qty} × ${p.item}`}
                    {p.description ? ` · ${p.description}` : ""}
                  </span>
                  <span>{p.start ? `${en ? "start" : "avvio"} ${dm(p.start)}` : <Completion row={p} lang={lang} />}</span>
                  <span className="itree-needs">{p.needs}</span>
                </div>
              </div>
              {customers.length === 0 ? (
                <span className="itree-link">{en ? "no customer line linked" : "nessuna riga cliente collegata"}</span>
              ) : (
                customers.map((cust) => (
                  <div key={cust.order}>
                    <span className="itree-link">{en ? "delivers to" : "consegna a"}</span>
                    <CustomerNode cust={cust} lang={lang} />
                  </div>
                ))
              )}
            </li>
          );
        })}
      </ul>
    </div>
  );
}
