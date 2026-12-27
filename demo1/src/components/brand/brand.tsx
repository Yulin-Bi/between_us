export function BrandMark({ className = "" }: { className?: string }) {
  return (
    <picture className={"brand-symbol " + className} aria-hidden="true">
      <img
        src="/assets/brand/logo/zhijian-mark.svg"
        alt=""
        width={64}
        height={64}
      />
    </picture>
  );
}
