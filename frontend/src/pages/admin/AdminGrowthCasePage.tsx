import React from 'react';
import { useParams, useSearchParams } from 'react-router-dom';
import GrowthCaseView from '../../components/growth/GrowthCaseView';

/** Back goes where the admin came from when that is another admin page (the
 *  State-to-case drill-down passes `?from=`); only a same-site /admin/ path is
 *  taken, never another site. */
const backTarget = (from: string | null): string =>
  from && from.startsWith('/admin/') && !from.startsWith('//') ? from : '/admin/growth';

/**
 * Full-page case drill-down, opened in a NEW TAB from a Learner Activities
 * summary-table row, or in place from the State-to-case page. The page itself
 * is shared with the learner's own case page — components/growth/GrowthCaseView.
 */
const AdminGrowthCasePage: React.FC = () => {
  const { childId } = useParams<{ childId: string }>();
  const [params] = useSearchParams();
  return <GrowthCaseView childId={Number(childId)} mode="admin" backTo={backTarget(params.get('from'))} />;
};

export default AdminGrowthCasePage;
