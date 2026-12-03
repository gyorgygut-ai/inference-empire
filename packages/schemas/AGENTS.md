# Schemas

**Source of Truth**:

- `api/*.schema.json`, `env/*.schema.json`, `workers/*.schema.json`, and `performance/*.schema.json` are the language-agnostic source of truth, including API-surface contracts, the root `.env` contract, worker contracts, and the shared performance-budget contract.
- The tracked root `.env` has a matching schema at `env/.env.schema.json`.
- Validate values after dotenvx decrypts the encrypted entries. `.env` values are static; do not use command substitutions or generate credentials at runtime.
- Keep provider and worker contract files flat inside their respective directories.
- API-surface contracts live flat inside `api/`. Reuse `api/base.schema.json` for the shared `input` and `output` contract; each surface defines its own input and output schemas. Keep the existing worker schemas authoritative for worker-specific input and output.
- Generated TypeScript and Python files are outputs; never edit them by hand.
- The generated TypeScript performance-budget contract is output under `packages/budgets/src/`; never edit it by hand.

**Generators**:

- `build-ts`: converts a JSON Schema to a Zod schema and TypeScript types.
  - **Options**: `source`, `out`
- `build-pydantic`: converts a JSON Schema to Pydantic v2 models with `datamodel-code-generator`.
  - **Options**: `source`, `out`
- Both targets receive `source` and `out` from their consuming target with Nx `options: "forward"`.
- Workspace-config cross-field constraints that JSON Schema cannot express live in the handwritten `config.schema.ts` wrapper around the generated `env/config.schema.ts`; never edit the generated file by hand.

**Consumers**:

- `router-runtime:prebuild` generates the TypeScript contracts into `packages/router/runtime/dist/`.
- The shared router deployment-values contract in `env/router-deploy.schema.json` is authoritative; `router-runtime:prebuild` generates its TypeScript output beside the JSON source. Profile-specific required deployment values are composed in `packages/schemas/router-deploy.schema.ts`.
- `worker-{family}:prebuild` generates the Pydantic contract inside that worker project.
- API packages generate TypeScript contracts from `api/*.schema.json` into package-local ignored `dist/` outputs.
- Worker `prebuild` generates Pydantic modules into worker-local `dist/`; these generated files are ignored and included in deployment bundles. Import them from `dist.*`; do not hand-edit generated files.

```json
{
  "dependsOn": [
    {
      "projects": ["schemas"],
      "target": "build-ts",
      "options": "forward"
    }
  ],
  "options": {
    "source": "packages/schemas/workers/flux2.schema.json",
    "out": "packages/router/runtime/dist/flux2.schema.ts"
  }
}
```

```json
{
  "dependsOn": [
    {
      "projects": ["schemas"],
      "target": "build-pydantic",
      "options": "forward"
    }
  ],
  "options": {
    "source": "packages/schemas/workers/flux2.schema.json",
    "out": "apps/workers/flux2/dist/contract_flux2.py"
  }
}
```

**Pydantic Command**:

```bash
datamodel-codegen \
  --input {options.source} \
  --input-file-type jsonschema \
  --output-model-type pydantic_v2.BaseModel \
  --output {options.out}
```
