#!/usr/bin/env -S npx tsx
import { mkdirSync, readFileSync, writeFileSync } from 'node:fs'
import { dirname } from 'node:path'
import { parseArgs } from 'node:util'
import $RefParser from '@apidevtools/json-schema-ref-parser'
import { jsonSchemaToZod } from 'x-to-zod'

const isRecord = (value: unknown): value is Record<string, unknown> =>
  typeof value === 'object' && value !== null && !Array.isArray(value)

function mergeSchema(target: Record<string, unknown>, source: Record<string, unknown>) {
  for (const [key, value] of Object.entries(source)) {
    if (key === 'allOf') {continue}
    if (key === 'required' && Array.isArray(target.required) && Array.isArray(value)) {
      target.required = [...new Set([...target.required, ...value])]
      continue
    }
    if (isRecord(target[key]) && isRecord(value)) {
      target[key] = mergeSchema({ ...target[key] }, value)
      continue
    }
    target[key] = value
  }
  return target
}

function flattenAllOf(schema: Record<string, unknown>): Record<string, unknown> {
  let result: Record<string, unknown> = {}
  if (Array.isArray(schema.allOf)) {
    for (const branch of schema.allOf) {
      if (isRecord(branch)) {result = mergeSchema(result, flattenAllOf(branch))}
    }
  }
  return mergeSchema(result, schema)
}

const readVoiceCatalog = (source: Record<string, unknown>) => {
  if (source['x-voice-catalog'] === undefined) {
    return undefined
  }

  const definitions = source.$defs
  if (!isRecord(definitions) || !isRecord(definitions.AvailabilityTarget)) {
    throw new Error('schema must define $defs.AvailabilityTarget')
  }

  const targets = definitions.AvailabilityTarget.enum
  if (!Array.isArray(targets) || targets.length === 0 || !targets.every((target): target is string => typeof target === 'string')) {
    throw new Error('$defs.AvailabilityTarget.enum must contain strings')
  }

  const catalog = source['x-voice-catalog']
  if (!Array.isArray(catalog) || catalog.length === 0) {
    throw new Error('schema must define a non-empty x-voice-catalog')
  }

  const entries = catalog.map((entry) => {
    if (!isRecord(entry) || typeof entry.id !== 'string' || !entry.id || typeof entry.name !== 'string' || !entry.name) {
      throw new Error('each x-voice-catalog entry must define a non-empty id and name')
    }
    if (entry.target !== undefined && (typeof entry.target !== 'string' || !targets.includes(entry.target))) {
      throw new Error(`voice ${entry.id} has an invalid target`)
    }
    return {
      id: entry.id,
      name: entry.name,
      ...(typeof entry.target === 'string' ? { target: entry.target } : {}),
    }
  })

  const ids = entries.map((entry) => entry.id)
  if (new Set(ids).size !== ids.length) {
    throw new Error('x-voice-catalog IDs must be unique')
  }

  return { targets, entries, ids }
}

async function generate(schemaPath: string, outPath: string) {
  const source: unknown = JSON.parse(readFileSync(schemaPath, 'utf8'))
  if (!isRecord(source)) {
    throw new Error('schema source must be an object')
  }
  const voiceCatalog = readVoiceCatalog(source)
  const resolved = await $RefParser.dereference(schemaPath)
  const schema = flattenAllOf(JSON.parse(JSON.stringify(resolved)))
  delete schema['x-voice-catalog']
  const code = jsonSchemaToZod(schema, {
    name: 'api',
    module: 'esm',
    type: true,
    zodVersion: 'v4',
  })
  const catalogCode = voiceCatalog ? `
export const availabilityTargetSchema = z.enum(${JSON.stringify(voiceCatalog.targets)})
export type AvailabilityTarget = z.infer<typeof availabilityTargetSchema>
export const availabilityTargets: ReadonlyArray<AvailabilityTarget> = ${JSON.stringify(voiceCatalog.targets)}
export const voiceIdSchema = z.enum(${JSON.stringify(voiceCatalog.ids)})
export type VoiceId = z.infer<typeof voiceIdSchema>
export type VoiceCatalogEntry = {
  id: VoiceId
  name: string
  target?: AvailabilityTarget
}
export const voiceCatalog: ReadonlyArray<VoiceCatalogEntry> = ${JSON.stringify(voiceCatalog.entries, null, 2)}
` : ''

  mkdirSync(dirname(outPath), { recursive: true })
  writeFileSync(outPath, `${code.trimEnd()}${catalogCode}\n`)
  console.log(outPath)
}

const { values } = parseArgs({
  options: {
    source: { type: 'string' },
    out: { type: 'string' },
  },
  allowPositionals: false,
  strict: true,
})

if (!values.source || !values.out) {
  throw new Error('usage: generate-zod-from-json.ts --source <schema-json> --out <output-ts>')
}

await generate(values.source, values.out)
