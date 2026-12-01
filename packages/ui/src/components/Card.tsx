import type { ReactNode } from "react"

export type CardProps = {
  children: ReactNode
  className?: string
}

export const Card = ({ children, className = "" }: CardProps) => (
  <div
    className={`rounded-3xl border border-border bg-card p-6 text-card-foreground shadow-sm ${className}`}
  >
    {children}
  </div>
)
