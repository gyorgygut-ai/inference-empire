import { z } from "zod"

export const api = z.object({ "$schema": z.string().optional(), "budgets": z.record(z.string(), z.record(z.string(), z.object({ "path": z.string().min(1), "secret_path": z.string().min(1).optional(), "health_path": z.string().min(1).optional(), "model": z.string().min(1).optional(), "fixture": z.string().min(1).optional(), "percentile": z.number().gte(0).lte(100), "acceptable": z.number().gte(0), "awesome": z.number().gte(0) }).strict())) }).strict()
export type Api = z.infer<typeof api>
