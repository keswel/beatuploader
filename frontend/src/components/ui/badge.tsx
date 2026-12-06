import * as React from "react";
import { cva, type VariantProps } from "class-variance-authority";
import { cn } from "@/lib/utils";

const badgeVariants = cva(
  "inline-flex items-center rounded-full border px-2 py-0.5 text-xs font-medium transition-colors focus:outline-none",
  {
    variants: {
      variant: {
        default: "border-transparent bg-sunken text-zinc-200 shadow-pressed",
        secondary: "border-transparent bg-sunken text-zinc-300 shadow-pressed",
        success: "border-emerald-900/50 bg-emerald-950/40 text-emerald-300",
        warning: "border-amber-900/50 bg-amber-950/40 text-amber-300",
        destructive: "border-red-900/50 bg-red-950/40 text-red-300",
        outline: "border-zinc-800 text-zinc-400 bg-transparent",
      },
    },
    defaultVariants: {
      variant: "default",
    },
  },
);

export interface BadgeProps
  extends React.HTMLAttributes<HTMLDivElement>,
    VariantProps<typeof badgeVariants> {}

function Badge({ className, variant, ...props }: BadgeProps) {
  return <div className={cn(badgeVariants({ variant }), className)} {...props} />;
}

export { Badge, badgeVariants };
