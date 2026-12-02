import { z } from "zod"

export const api = z.object({ "SECRET_GROQ_API_KEY": z.string().min(32) })
export type Api = z.infer<typeof api>
