import { Check } from 'lucide-react';
import { useTranslation } from 'react-i18next';
import { cn } from '../../lib/utils';

export interface WizardStep {
  id: string;
  label: string;
  completed: boolean;
}

interface WizardProgressProps {
  currentStep: number;
  steps: WizardStep[];
}

/**
 * Step progress indicator component for the onboarding wizard.
 * Displays numbered circles connected by lines, with visual states
 * for completed, current, and upcoming steps.
 */
export function WizardProgress({ currentStep, steps }: WizardProgressProps) {
  const { t } = useTranslation('onboarding');

  return (
    // eslint-disable-next-line jsx-a11y/no-redundant-roles -- Safari/VoiceOver drops the implicit list role when list-style is none
    <ol role="list" className="flex items-center justify-center" aria-label={t('wizard.progressLabel')}>
      {steps.map((step, index) => {
        const isCompleted = step.completed;
        const isCurrent = index === currentStep;
        const isUpcoming = index > currentStep;

        return (
          <li key={step.id} className="flex items-center" aria-current={isCurrent ? 'step' : undefined}>
            {/* Step indicator circle */}
            <div className="flex flex-col items-center">
              <div
                className={cn(
                  'flex h-10 w-10 items-center justify-center rounded-full border-2 text-sm font-semibold transition-all duration-200',
                  isCompleted && 'border-primary bg-primary text-primary-foreground',
                  isCurrent && !isCompleted && 'border-primary bg-background text-primary',
                  isUpcoming && 'border-muted-foreground/40 bg-background text-muted-foreground'
                )}
              >
                {isCompleted ? (
                  <Check className="h-5 w-5" aria-hidden="true" />
                ) : (
                  <span aria-hidden="true">{index + 1}</span>
                )}
              </div>
              {/* Step label below circle */}
              <span
                className={cn(
                  'mt-2 text-xs font-medium text-center max-w-[80px] truncate',
                  isCompleted && 'text-primary',
                  isCurrent && !isCompleted && 'text-primary',
                  isUpcoming && 'text-muted-foreground'
                )}
              >
                {step.label}
              </span>
              {isCompleted && <span className="sr-only">, {t('wizard.stepCompleted')}</span>}
            </div>

            {/* Connecting line (not after last step) */}
            {index < steps.length - 1 && (
              <div
                aria-hidden="true"
                className={cn(
                  'mx-2 h-0.5 w-12 transition-colors duration-200',
                  step.completed ? 'bg-primary' : 'bg-muted-foreground/40'
                )}
              />
            )}
          </li>
        );
      })}
    </ol>
  );
}
