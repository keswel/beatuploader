import * as React from "react";
import { cn } from "@/lib/utils";

/** The sunken text-field look, for the selects and textareas `Input` doesn't cover. */
export const fieldClass =
  "rounded-[9px] border-0 bg-sunken text-sm text-foreground shadow-pressed placeholder:text-zinc-600 focus-ring";

const Input = React.forwardRef<HTMLInputElement, React.InputHTMLAttributes<HTMLInputElement>>(
  ({ className, type, ...props }, ref) => {
    return (
      <input
        type={type}
        className={cn(
          "flex h-9 w-full px-3 py-1 file:border-0 file:bg-transparent file:text-sm file:font-medium disabled:cursor-not-allowed disabled:opacity-50",
          fieldClass,
          className,
        )}
        ref={ref}
        {...props}
      />
    );
  },
);
Input.displayName = "Input";

export { Input };
