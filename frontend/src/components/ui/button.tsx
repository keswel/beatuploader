import * as React from "react";
import { Slot } from "@radix-ui/react-slot";
import { motion, type HTMLMotionProps } from "motion/react";
import { cva, type VariantProps } from "class-variance-authority";
import { cn } from "@/lib/utils";

const buttonVariants = cva(
  "relative inline-flex items-center justify-center gap-2 whitespace-nowrap rounded-[9px] text-sm font-medium transition-[box-shadow,background-color,color,transform,filter] duration-150 ease-out-spring active:translate-y-px focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-lilac/70 disabled:pointer-events-none disabled:opacity-50 [&_svg]:size-4 [&_svg]:shrink-0 select-none",
  {
    variants: {
      variant: {
        // The one solid lilac control on a screen: its main action.
        default:
          "bg-lilac text-on-lilac font-semibold shadow-lilac hover:brightness-105 active:shadow-lilac-pressed",
        secondary:
          "bg-raised text-foreground shadow-raised hover:shadow-raised-hi active:shadow-pressed",
        outline:
          "bg-raised text-zinc-200 shadow-raised hover:text-foreground hover:shadow-raised-hi active:shadow-pressed",
        ghost:
          "text-zinc-400 hover:text-foreground hover:bg-raised hover:shadow-raised active:shadow-pressed",
        destructive:
          "bg-raised text-red-400 shadow-raised hover:shadow-raised-hi active:shadow-pressed",
        link: "text-foreground underline-offset-4 hover:underline active:translate-y-0",
      },
      size: {
        default: "h-9 px-4 py-2",
        sm: "h-8 px-3 text-xs",
        lg: "h-10 px-6",
        icon: "h-9 w-9",
      },
    },
    defaultVariants: {
      variant: "default",
      size: "default",
    },
  },
);

type MotionButtonProps = HTMLMotionProps<"button">;

export interface ButtonProps
  extends Omit<MotionButtonProps, "ref">,
    VariantProps<typeof buttonVariants> {
  asChild?: boolean;
}

const Button = React.forwardRef<HTMLButtonElement, ButtonProps>(
  ({ className, variant, size, asChild = false, ...props }, ref) => {
    if (asChild) {
      // eslint-disable-next-line @typescript-eslint/no-explicit-any
      const { children, ...rest } = props as any;
      return (
        <Slot
          className={cn(buttonVariants({ variant, size, className }))}
          ref={ref}
          {...rest}
        >
          {children}
        </Slot>
      );
    }
    return (
      // Presses down 1px (active:translate-y-px) instead of scaling: the soft
      // material reads as a physical key, and text never blurs mid-scale.
      <motion.button
        ref={ref}
        className={cn(buttonVariants({ variant, size, className }))}
        {...props}
      />
    );
  },
);
Button.displayName = "Button";

export { Button, buttonVariants };
