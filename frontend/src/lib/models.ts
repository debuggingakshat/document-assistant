export const models = [
  { id: "gemini-3.5-flash-lite", name: "Gemini 3.5 Flash Lite", tag: "Recommended" },
  { id: "gemini-3.8-flash", name: "Gemini 3.8 Flash", tag: "Flash" },
  { id: "gemini-3-flash-preview", name: "Gemini 3 Flash", tag: "Preview" },
  { id: "gemini-flash-lite-latest", name: "Gemini Flash Lite", tag: "Latest" },
] as const

export function selectedModelId() {
  const saved = typeof window === "undefined" ? null : localStorage.getItem("selected_llm_model")
  if (saved === "gemini-3-flash") return "gemini-3-flash-preview"
  if (saved === "gemini-2.0-flash-lite") return "gemini-flash-lite-latest"
  return models.find(m => m.id === saved)?.id ?? models[0].id
}

// Historical messages retain the model recorded at generation time.
export function modelLabel(id?: string | null) {
  if (!id) return "Model unknown"
  const current = models.find(m => m.id === id)
  if (current) return current.name
  if (id === "gemini-flash-latest") return "Gemini Flash"
  const match = /^gemini-([\d.]+)-flash(-lite)?(?:-preview)?$/.exec(id)
  return match ? `Gemini ${match[1]} Flash${match[2] ? " Lite" : ""}` : id
}
