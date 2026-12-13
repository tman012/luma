/** The phone movie and show sheets' Cast & crew: a row of round photos that scrolls sideways. A tap opens the person. */
import { StagedBox } from '@/components/motion/useStagedMount';
import { CastPhoto } from '@/components/media/CastPhoto';
import { useModalHost } from '@/contexts/ModalHostContext';
import { PERSON_FALLBACK_SVG, getCastImageUrl, type CastMember } from '@/utils/modalParsers';

/** The row's box before its photos mount: photo 90 + 8, name and character lines, the row's 10 px padding. */
const CAST_RAIL_RESERVE = 170;

export function PhoneCastRow({ cast, ready, titleShadow, onPersonSearch }: {
  cast: CastMember[];
  /** The sheet has revealed: photos may load. */
  ready: boolean;
  titleShadow?: string;
  onPersonSearch?: (name: string, personId?: number) => void;
}) {
  const modalHost = useModalHost();
  if (!cast.length) return null;
  return (
    <div style={{ marginBottom: '20px', textAlign: 'left' }}>
      <h2
        style={{
          fontSize: '18px',
          fontWeight: 600,
          color: '#fff',
          textShadow: titleShadow,
          margin: '0 0 10px',
          padding: '0 16px',
        }}
      >
        Cast &amp; crew
      </h2>
      <StagedBox at={1} reserve={CAST_RAIL_RESERVE}
        style={{
          display: 'flex',
          gap: '20px',
          padding: '10px 16px',
          overflowX: 'auto',
          WebkitOverflowScrolling: 'touch',
          scrollbarWidth: 'none',
        }}
      >
        {cast.map((member, idx) => {
          const imgUrl = getCastImageUrl(member);
          return (
            <div
              key={`cast-${member.name}-${idx}`}
              onClick={() => {
                if (member.tmdbPersonId) {
                  modalHost.openPerson({ personId: member.tmdbPersonId, personName: member.name });
                } else {
                  onPersonSearch?.(member.name, member.tmdbPersonId);
                }
              }}
              style={{
                flexShrink: 0,
                width: '90px',
                textAlign: 'center',
                cursor: 'pointer',
              }}
            >
              <CastPhoto
                src={imgUrl}
                alt={member.name}
                ready={ready}
                fallback={PERSON_FALLBACK_SVG}
                style={{
                  width: '90px',
                  height: '90px',
                  borderRadius: '50%',
                  objectFit: 'cover',
                  background: 'rgba(255,255,255,0.1)',
                  marginBottom: '8px',
                }}
              />
              <p
                style={{
                  fontSize: '13px',
                  fontWeight: 500,
                  color: 'rgba(255,255,255,0.9)',
                  margin: '0 0 2px',
                  lineHeight: 1.3,
                  wordWrap: 'break-word',
                }}
              >
                {member.name}
              </p>
              {(member.character || member.role) && (
                <p
                  style={{
                    fontSize: '12px',
                    color: 'rgba(255,255,255,0.7)',
                    margin: 0,
                    lineHeight: 1.3,
                  }}
                >
                  {member.character ?? member.role}
                </p>
              )}
            </div>
          );
        })}
      </StagedBox>
    </div>
  );
}
