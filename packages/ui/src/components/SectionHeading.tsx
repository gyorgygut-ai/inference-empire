import type { ReactNode } from "react"

export type SectionHeadingProps = {
  title: ReactNode
  eyebrow?: ReactNode
  description?: ReactNode
  className?: string
}

export const SectionHeading = ({
  title,
  eyebrow,
  description,
  className = "",
}: SectionHeadingProps) => (
  <header className={className}>
    {eyebrow && (
      <p className="text-xs font-semibold uppercase tracking-[0.2em] text-muted-foreground">
        {eyebrow}
      </p>
    )}
    <h2 className="mt-2 text-xl font-semibold text-foreground">{title}</h2>
    {description && (
      <p className="mt-1 text-sm text-muted-foreground">{description}</p>
    )}
  </header>
)
