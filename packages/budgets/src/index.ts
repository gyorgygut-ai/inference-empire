import type { Api } from './performance-budgets.schema.js'
import { api } from './performance-budgets.schema.js'

export const budgetsSchema = api
export type PerformanceBudgets = Api
export type PerformanceBudget =
  PerformanceBudgets['budgets'][string][string]
