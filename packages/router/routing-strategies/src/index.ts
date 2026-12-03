export class NoRoutingOptionsError extends Error {
  constructor() {
    super('No routing options available')
    this.name = 'NoRoutingOptionsError'
  }
}

export function firstOption<Option>(options: readonly Option[]): Option {
  const [first] = options
  if (first === undefined) {throw new NoRoutingOptionsError()}
  return first
}
