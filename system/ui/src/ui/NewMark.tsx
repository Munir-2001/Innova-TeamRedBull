import type { Lang } from "../api/engine";

const TEXT: Record<Lang, { label: string; title: string }> = {
  en: { label: "New", title: "Arrived since you last opened this screen" },
  it: { label: "Nuovo", title: "Arrivato dall'ultima volta che hai aperto questa pagina" },
};

/** A row the mail listener added since the planner last looked (text, never colour alone). */
export function NewMark({ lang }: { lang: Lang }) {
  return (
    <span className="new-mark" data-testid="new-mark" title={TEXT[lang].title}>
      {TEXT[lang].label}
    </span>
  );
}
