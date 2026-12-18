// Positive-only search normalization and token matching for Layer-1 taxonomy cards

export function normalizeSearchText(raw) {
  return String(raw || "")
    .normalize("NFD")
    .replace(/\p{Diacritic}/gu, "")
    .toLowerCase()
    .replace(/['\u2019]/g, "")
    .replace(/[-_/.,;:()\u2013\u2014]+/g, " ")
    .replace(/\s+/g, " ")
    .trim();
}

export function buildPositiveSearchHaystack(lbl) {
  // Index strictly positive descriptors: code, title, summary, positive cues, positive subtypes & notes
  const positiveSubs = (lbl.subtypes || []).filter((s) => s !== "type_unclear");
  const positiveSubLabels = Object.entries(lbl.subtype_labels || {})
    .filter(([k]) => k !== "type_unclear")
    .map(([, v]) => v);
  const positiveSubNotes = Object.entries(lbl.subtype_notes || {})
    .filter(([k]) => k !== "type_unclear")
    .map(([, v]) => v);
  return normalizeSearchText(
    [
      lbl.code,
      lbl.label,
      lbl.summary || lbl.definition || "",
      ...(lbl.include_bullets || []),
      ...positiveSubs,
      ...positiveSubLabels,
      ...positiveSubNotes,
      ...(lbl.regional_anchors || []),
    ].join(" ")
  );
}

export function tokenizeSearchQuery(searchQuery) {
  const norm = normalizeSearchText(searchQuery);
  return norm ? norm.split(" ") : [];
}

export function matchesSearchTokens(haystack, tokens) {
  return tokens.every((tok) => haystack.includes(tok));
}
