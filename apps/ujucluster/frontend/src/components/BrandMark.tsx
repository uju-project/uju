/**
 * 앱의 아이콘입니다. 이어진 노드 세 대이고, 노란 점은 계산 중인 노드입니다.
 *
 * `public/favicon.svg` 와 같은 그림이므로 두 파일을 함께 고칩니다. 이 그림은 테마의 강조색을 씁니다.
 */
export function BrandMark({ className }: { className?: string }) {
  return (
    <svg viewBox="0 0 32 32" className={className} aria-hidden="true">
      <rect x="1" y="1" width="30" height="30" rx="8" className="fill-primary" />
      <path
        d="M9.5 21.5 15.5 9.5 23 18.5Z"
        fill="none"
        className="stroke-primary-foreground"
        strokeOpacity="0.5"
        strokeWidth="1.6"
        strokeLinejoin="round"
      />
      <circle cx="9.5" cy="21.5" r="3" className="fill-primary-foreground" />
      <circle cx="15.5" cy="9.5" r="3" className="fill-primary-foreground" />
      <circle cx="23" cy="18.5" r="3" fill="#ffd166" />
    </svg>
  );
}
