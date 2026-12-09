import React from 'react';
import { Gauge, Check, Users } from 'lucide-react';

export type AppTab = 'calculator' | 'optimizer' | 'send' | 'stress';

interface HeaderProps {
  activeTab: AppTab;
  onStep: (tab: AppTab) => void;
  isAdminUnlocked?: boolean;
  onOpenClients?: () => void;
}

// Parcours en 3 étapes : Saisir → Découper → Envoyer vers D365
export const STEPS: { tab: AppTab; label: string }[] = [
  { tab: 'calculator', label: 'Saisir' },
  { tab: 'optimizer', label: 'Découper' },
  { tab: 'send', label: 'Envoyer vers D365' },
];

export const Header: React.FC<HeaderProps> = ({ activeTab, onStep, isAdminUnlocked = false, onOpenClients }) => {
  const current = STEPS.findIndex((s) => s.tab === activeTab);
  return (
    <header className="no-print bg-faco-blue border-b-2 border-faco-orange sticky top-0 z-30">
      <div className="max-w-7xl mx-auto px-4 sm:px-6 lg:px-8">
        <div className="flex items-center justify-between gap-4 h-14">
          <div className="flex items-center gap-2.5 shrink-0">
            <div className="w-8 h-8 rounded-md bg-white flex items-center justify-center font-extrabold text-faco-blue text-sm tracking-tight relative">
              FZ
              <span className="w-2 h-2 rounded-full bg-faco-orange absolute -bottom-0.5 -right-0.5 border border-faco-blue" />
            </div>
            <span className="hidden md:inline text-base font-extrabold tracking-tight text-white">
              FACO<span className="text-faco-blue-200">ZINC</span>
            </span>
          </div>

          <nav aria-label="Étapes" className="flex items-center min-w-0">
            <ol className="flex items-center gap-1 sm:gap-2">
              {STEPS.map((s, i) => {
                const isActive = i === current;
                const isDone = current > i;
                return (
                  <li key={s.tab} className="flex items-center gap-1 sm:gap-2">
                    {i > 0 && <span className="w-4 sm:w-8 h-px bg-white/30" aria-hidden="true" />}
                    <button
                      type="button"
                      onClick={() => onStep(s.tab)}
                      aria-current={isActive ? 'step' : undefined}
                      className={`flex items-center gap-2 pl-1 pr-3 py-1 rounded-full text-xs font-semibold transition-colors cursor-pointer ${
                        isActive ? 'bg-white text-faco-blue' : 'text-white/85 hover:bg-white/10'
                      }`}
                    >
                      <span
                        className={`w-6 h-6 rounded-full flex items-center justify-center text-[11px] font-bold ${
                          isActive
                            ? 'bg-faco-blue text-white'
                            : isDone
                            ? 'bg-faco-sky text-white'
                            : 'bg-white/15 text-white'
                        }`}
                      >
                        {isDone ? <Check className="w-3.5 h-3.5" /> : i + 1}
                      </span>
                      <span className={isActive ? '' : 'hidden sm:inline'}>{s.label}</span>
                    </button>
                  </li>
                );
              })}
            </ol>
          </nav>

          <div className="shrink-0 flex justify-end gap-1 min-w-8">
            {isAdminUnlocked && onOpenClients && (
              <button
                type="button"
                onClick={onOpenClients}
                data-clients-toggle
                title="Clients"
                aria-label="Clients"
                className="p-1.5 rounded-lg cursor-pointer text-white/80 hover:bg-white/10"
              >
                <Users className="w-4 h-4" />
              </button>
            )}
            {isAdminUnlocked && (
              <button
                type="button"
                onClick={() => onStep('stress')}
                title="Admin"
                aria-label="Admin"
                className={`p-1.5 rounded-lg cursor-pointer ${
                  activeTab === 'stress' ? 'bg-white text-faco-blue' : 'text-white/80 hover:bg-white/10'
                }`}
              >
                <Gauge className="w-4 h-4" />
              </button>
            )}
          </div>
        </div>
      </div>
    </header>
  );
};

// Titre d'étape : une phrase d'aide, pas plus
export const StepIntro: React.FC<{ step: number; title: string; hint: string; children?: React.ReactNode }> = ({
  step,
  title,
  hint,
  children,
}) => (
  <div className="flex flex-wrap items-end justify-between gap-3">
    <div>
      <div className="text-[11px] font-bold uppercase tracking-wider text-faco-sky">Étape {step} sur 3</div>
      <h1 className="text-xl font-bold text-faco-text leading-tight">{title}</h1>
      <p className="text-sm text-slate-500 mt-0.5">{hint}</p>
    </div>
    {children}
  </div>
);

// Bouton « Suivant » en bas d'une étape
export const NextStep: React.FC<{ label: string; onClick: () => void; secondary?: React.ReactNode }> = ({
  label,
  onClick,
  secondary,
}) => (
  <div className="no-print flex flex-wrap items-center justify-end gap-3 pt-2">
    {secondary}
    <button
      type="button"
      onClick={onClick}
      className="px-5 py-2.5 bg-faco-blue hover:bg-faco-blue-dark text-white font-semibold rounded-lg text-sm flex items-center gap-2 shadow-xs cursor-pointer"
    >
      <span>{label}</span>
      <span aria-hidden="true">→</span>
    </button>
  </div>
);
