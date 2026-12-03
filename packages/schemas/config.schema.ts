import { z } from 'zod'
import { api as runtimeConfigSchema } from './env/config.schema'

const parsedConfigSchema = runtimeConfigSchema.extend({
  DEV_ROUTER_FLUX2_PORT: z.coerce.number().pipe(runtimeConfigSchema.shape.DEV_ROUTER_FLUX2_PORT),
  DEV_ROUTER_TINYSD_PORT: z.coerce.number().pipe(runtimeConfigSchema.shape.DEV_ROUTER_TINYSD_PORT),
  DEV_ROUTER_OPENAI_GPT_OSS_20B_PORT: z.coerce.number().pipe(runtimeConfigSchema.shape.DEV_ROUTER_OPENAI_GPT_OSS_20B_PORT),
  DEV_ROUTER_FLUX2_IMAGE_EDITS_PORT: z.coerce.number().pipe(runtimeConfigSchema.shape.DEV_ROUTER_FLUX2_IMAGE_EDITS_PORT),
  DEV_ROUTER_TINYSD_IMAGE_GENERATIONS_PORT: z.coerce.number().pipe(runtimeConfigSchema.shape.DEV_ROUTER_TINYSD_IMAGE_GENERATIONS_PORT),
  DEV_ROUTER_FLUX2_INSPECTOR_PORT: z.coerce.number().pipe(runtimeConfigSchema.shape.DEV_ROUTER_FLUX2_INSPECTOR_PORT),
  DEV_ROUTER_TINYSD_INSPECTOR_PORT: z.coerce.number().pipe(runtimeConfigSchema.shape.DEV_ROUTER_TINYSD_INSPECTOR_PORT),
  DEV_ROUTER_OPENAI_GPT_OSS_20B_INSPECTOR_PORT: z.coerce.number().pipe(runtimeConfigSchema.shape.DEV_ROUTER_OPENAI_GPT_OSS_20B_INSPECTOR_PORT),
  DEV_ROUTER_FLUX2_IMAGE_EDITS_INSPECTOR_PORT: z.coerce.number().pipe(runtimeConfigSchema.shape.DEV_ROUTER_FLUX2_IMAGE_EDITS_INSPECTOR_PORT),
  DEV_ROUTER_TINYSD_IMAGE_GENERATIONS_INSPECTOR_PORT: z.coerce.number().pipe(runtimeConfigSchema.shape.DEV_ROUTER_TINYSD_IMAGE_GENERATIONS_INSPECTOR_PORT),
  DEV_FACE_VALUE_PORT: z.coerce.number().pipe(runtimeConfigSchema.shape.DEV_FACE_VALUE_PORT),
  DEV_APU_PORT: z.coerce.number().pipe(runtimeConfigSchema.shape.DEV_APU_PORT),
  DEV_VOICE_WORKER_PORT: z.coerce.number().pipe(runtimeConfigSchema.shape.DEV_VOICE_WORKER_PORT),
  DEV_WORKER_FLUX2_CLOUDFLARE_PORT: z.coerce.number().pipe(runtimeConfigSchema.shape.DEV_WORKER_FLUX2_CLOUDFLARE_PORT),
  DEV_WORKER_FLUX2_CLOUDFLARE_INSPECTOR_PORT: z.coerce.number().pipe(runtimeConfigSchema.shape.DEV_WORKER_FLUX2_CLOUDFLARE_INSPECTOR_PORT),
  DEV_STT_WORKER_PORT: z.coerce.number().pipe(runtimeConfigSchema.shape.DEV_STT_WORKER_PORT),
  DEV_LLM_WORKER_PORT: z.coerce.number().pipe(runtimeConfigSchema.shape.DEV_LLM_WORKER_PORT),
  DEV_TTS_STUB_PORT: z.coerce.number().pipe(runtimeConfigSchema.shape.DEV_TTS_STUB_PORT),
  DEV_TTS_WORKER_PORT: z.coerce.number().pipe(runtimeConfigSchema.shape.DEV_TTS_WORKER_PORT),
  LLM_CHAT_COMPLETIONS_MAX_TOKENS: z.coerce.number().pipe(runtimeConfigSchema.shape.LLM_CHAT_COMPLETIONS_MAX_TOKENS),
  DEV_WEBRTC_WORKER_PORT: z.coerce.number().pipe(runtimeConfigSchema.shape.DEV_WEBRTC_WORKER_PORT),
  DEV_WEBRTC_BENCH_PORT: z.coerce.number().pipe(runtimeConfigSchema.shape.DEV_WEBRTC_BENCH_PORT),
})

export const configSchema = parsedConfigSchema.refine(
  config => new Set([
    config.DEV_ROUTER_FLUX2_PORT,
    config.DEV_ROUTER_TINYSD_PORT,
    config.DEV_ROUTER_OPENAI_GPT_OSS_20B_PORT,
    config.DEV_ROUTER_FLUX2_IMAGE_EDITS_PORT,
    config.DEV_ROUTER_TINYSD_IMAGE_GENERATIONS_PORT,
    config.DEV_ROUTER_FLUX2_INSPECTOR_PORT,
    config.DEV_ROUTER_TINYSD_INSPECTOR_PORT,
    config.DEV_ROUTER_OPENAI_GPT_OSS_20B_INSPECTOR_PORT,
    config.DEV_ROUTER_FLUX2_IMAGE_EDITS_INSPECTOR_PORT,
    config.DEV_ROUTER_TINYSD_IMAGE_GENERATIONS_INSPECTOR_PORT,
    config.DEV_FACE_VALUE_PORT,
    config.DEV_APU_PORT,
    config.DEV_VOICE_WORKER_PORT,
    config.DEV_WORKER_FLUX2_CLOUDFLARE_PORT,
    config.DEV_WORKER_FLUX2_CLOUDFLARE_INSPECTOR_PORT,
    config.DEV_STT_WORKER_PORT,
    config.DEV_LLM_WORKER_PORT,
    config.DEV_TTS_STUB_PORT,
    config.DEV_TTS_WORKER_PORT,
    config.DEV_WEBRTC_WORKER_PORT,
    config.DEV_WEBRTC_BENCH_PORT,
  ]).size === 21,
  { message: 'Development ports must be distinct' },
).refine(
  config => new Set([
    config.ROUTER_FLUX2_AUTH_TOKEN,
    config.ROUTER_TINYSD_AUTH_TOKEN,
    config.ROUTER_FLUX2_IMAGE_EDITS_AUTH_TOKEN,
    config.ROUTER_TINYSD_IMAGE_GENERATIONS_AUTH_TOKEN,
  ]).size === 4,
  { message: 'Each router profile must use a distinct router token' },
).refine(
  config => new Set([
    config.STT_AUDIO_TRANSCRIPTIONS_API_KEY,
    config.LLM_CHAT_COMPLETIONS_API_KEY,
    config.TTS_AUDIO_SPEECH_API_KEY,
    config.VOICE_WORKER_AUTH_TOKEN,
  ]).size === 4,
  { message: 'Voice service credentials must be distinct' },
)

export const envSchema = configSchema
