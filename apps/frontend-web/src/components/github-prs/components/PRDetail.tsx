import { useTranslation } from 'react-i18next';
import { Card, CardContent } from '../../ui/card';
import { MarkdownBody } from '../../ui/MarkdownBody';
import { ScrollArea } from '../../ui/scroll-area';
import { PRHeader } from './PRHeader';
import type { PRData } from '../hooks/useGitHubPRs';

interface PRDetailProps {
  pr: PRData;
}

export function PRDetail({ pr }: PRDetailProps) {
  const { t } = useTranslation('common');

  return (
    <ScrollArea className="flex-1">
      <div className="p-6 max-w-5xl mx-auto space-y-6">
        <PRHeader pr={pr} />

        {/* Description */}
        <Card>
          <CardContent className="pt-6">
            <h3 className="text-sm font-medium text-muted-foreground mb-2">{t('prReview.description')}</h3>
            <ScrollArea className="h-[400px] w-full rounded-md border p-4 bg-muted/10">
              {pr.body ? (
                <MarkdownBody source={pr.body} />
              ) : (
                <p className="text-sm text-muted-foreground italic">{t('prReview.noDescription')}</p>
              )}
            </ScrollArea>
          </CardContent>
        </Card>
      </div>
    </ScrollArea>
  );
}
