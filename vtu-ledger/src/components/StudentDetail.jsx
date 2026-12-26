import { useState } from 'react';
import { api } from '../api/client.js';
import { useApi } from '../hooks/useApi.js';
import { formatPoints, statusLabel } from '../utils/format.js';
import { Badge, DetailList, ErrorState, Loading } from './ui.jsx';
import { Drawer, DrawerSection } from './Drawer.jsx';
import { DocumentList } from './Documents.jsx';
import { LedgerTable, PointsProgress } from './Ledger.jsx';
import { semesterLabel } from './StudentFilters.jsx';

/**
 * One student's record in a side panel (GET /students/{usn}; the backend scopes it: Dean all, HOD own department).
 * `ledgerAction(award, student, refresh)` adds a column to the ledger. `children(student, refresh)` renders extra sections (the Dean's status change). Read-only otherwise.
 */
export function StudentDrawer({ usn, onClose, departmentName, ledgerAction, children }) {
  const [key, setKey] = useState(0);
  const { data: s, error, reload } = useApi(({ signal }) => api.get(`/students/${encodeURIComponent(usn)}`, { signal }), [usn, key], { enabled: !!usn });
  const shown = s && s.usn === usn ? s : null;
  return (
    <Drawer open={!!usn} onClose={onClose} size="xl" title={shown ? shown.name : usn || ''} sub={shown ? `${shown.usn} · ${departmentName?.(shown.department_code) || shown.department_code}` : null}>
      {!usn ? null : !shown ? (error ? (
        <>
          <ErrorState error={error} title={error.status === 404 ? 'Student not available' : 'Could not load this student'} onRetry={error.status === 404 ? null : reload} />
          {error.status === 404 && <p className="text-xs text-mute">You can only open students within your access. An unknown USN and a student outside your access give the same answer.</p>}
        </>
      ) : <Loading label="Loading student…" />) : (
        <>
          {error && <ErrorState error={error} title="Could not refresh" onRetry={reload} />}
          <PointsProgress summary={shown} compact />
          <DetailList items={[
            ['USN', <span className="font-mono">{shown.usn}</span>],
            shown.admission_number && shown.admission_number !== shown.usn && ['Admission number', <span className="font-mono">{shown.admission_number}</span>],
            shown.admission_year && ['Admitted', shown.admission_year],
            ['Department', departmentName?.(shown.department_code) ? `${departmentName(shown.department_code)} (${shown.department_code})` : shown.department_code],
            ['Entry type', `${statusLabel(shown.entry_type)} entry`],
            ['Semester', semesterLabel(shown.current_semester)],
            ['Status', <Badge s={shown.student_status} />],
            ['Earned / required', `${formatPoints(shown.earned_points)} / ${formatPoints(shown.required_points)}`],
          ]} />
          {children?.(shown, () => setKey((k) => k + 1))}
          <DrawerSection title="Ledger history"><LedgerTable ledger={shown.ledger || []} showIds action={ledgerAction && ((l) => ledgerAction(l, shown, () => setKey((k) => k + 1)))} empty="No awards yet." /></DrawerSection>
          <DrawerSection title="Documents"><DocumentList query={{ usn: shown.usn }} reloadKey={key} empty="No documents for this student." /></DrawerSection>
        </>
      )}
    </Drawer>
  );
}
