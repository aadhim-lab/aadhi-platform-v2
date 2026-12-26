export function LogoMark({ size = 34 }: { size?: number }) {
  return <img src="/logo.svg" width={size} height={size} alt="" aria-hidden />;
}
export function Brand() {
  return (
    <div className="brand">
      <LogoMark />
      <div><b>ASF</b><small>Autonomous Solutions Factory</small></div>
    </div>
  );
}
