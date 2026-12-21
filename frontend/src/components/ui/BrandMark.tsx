export function BrandMark({ size = 36 }: { size?: number }) {
  return (
    <svg
      className="qc-brand-mark"
      width={size}
      height={size}
      viewBox="0 0 40 40"
      fill="none"
      role="img"
      aria-label="QueryCoach mark"
    >
      <rect x="1" y="1" width="38" height="38" rx="12" fill="#1557A6" />
      <path d="M9 12.5C9 10.6 13.9 9 20 9s11 1.6 11 3.5S26.1 16 20 16 9 14.4 9 12.5Z" stroke="#fff" strokeWidth="1.8" />
      <path d="M9 12.5v6c0 1.9 4.9 3.5 11 3.5 1.5 0 2.9-.1 4.2-.3M9 18.5v6c0 1.9 4.9 3.5 11 3.5 1 0 1.9-.1 2.8-.2" stroke="#fff" strokeWidth="1.8" strokeLinecap="round" />
      <path d="M9 24.5v3C9 29.4 13.9 31 20 31" stroke="#fff" strokeWidth="1.8" strokeLinecap="round" />
      <path d="m21 25 3.2-3.2 2.5 2.5 5-5" stroke="#8FD2FF" strokeWidth="2.4" strokeLinecap="round" strokeLinejoin="round" />
      <circle cx="31.7" cy="19.2" r="1.8" fill="#B9E4FF" />
    </svg>
  );
}
