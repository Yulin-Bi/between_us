import { Slot } from "@radix-ui/react-slot";
import { cva, type VariantProps } from "class-variance-authority";
import { clsx } from "clsx";
import { twMerge } from "tailwind-merge";
import type { ButtonHTMLAttributes } from "react";
const variants = cva("button", {
  variants: {
    variant: {
      default: "primary",
      outline: "outline",
      ghost: "ghost",
      danger: "danger",
    },
  },
  defaultVariants: { variant: "default" },
});
export function Button({
  className,
  variant,
  asChild = false,
  loading = false,
  disabled,
  children,
  ...props
}: ButtonHTMLAttributes<HTMLButtonElement> &
  VariantProps<typeof variants> & { asChild?: boolean; loading?: boolean }) {
  if (asChild) {
    return (
      <Slot
        className={twMerge(clsx(variants({ variant }), className))}
        {...props}
      >
        {children}
      </Slot>
    );
  }
  return (
    <button
      className={twMerge(
        clsx(variants({ variant }), loading && "is-loading", className),
      )}
      disabled={disabled || loading}
      aria-busy={loading || props["aria-busy"] || undefined}
      {...props}
    >
      {loading ? (
        <>
          <span className="btn-content">{children}</span>
          <span className="btn-spinner" aria-hidden="true" />
        </>
      ) : (
        children
      )}
    </button>
  );
}
