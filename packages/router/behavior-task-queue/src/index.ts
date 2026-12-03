import type { z } from 'zod'
import { api } from '../dist/api.schema'

const inputSchema = api.shape.input
const outputSchema = api.shape.output
export type QueueInput = z.infer<typeof inputSchema>
export type QueueOutput = z.infer<typeof outputSchema>

export async function submitTask(
  value: unknown,
  enqueue: (input: QueueInput['input']) => Promise<unknown>,
): Promise<QueueOutput> {
  const input = inputSchema.parse(value)
  const output = outputSchema.parse(await enqueue(input.input))
  if (!('task_id' in output)) {throw new Error('Queue returned a status response instead of a task ID')}
  return output
}

export async function fetchTaskStatus(
  taskId: string,
  fetchStatus: (taskId: string) => Promise<unknown>,
): Promise<QueueOutput> {
  const output = outputSchema.parse(await fetchStatus(taskId))
  if (!('status' in output)) {throw new Error('Task status lookup returned a queue response instead of status')}
  return output
}
