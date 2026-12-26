import { DEAN_EVENT_DOCUMENT_TYPES, defaultEventDocumentType } from '../api/documents.js';
import { useAuth } from '../context/AuthContext.jsx';
import { Page } from '../components/ui.jsx';
import { EventsWorkspace } from '../components/Events.jsx';

/**
 * All events. The Dean manages non-club events (club_id NULL) and the events they created for a club. Events a club
 * lead created are read-only here: the backend lets only that club's lead change them.
 */
export default function DeanEvents() {
  const { user } = useAuth();
  return (
    <Page title="Events" sub="Every club and non-club event. You manage non-club events and the events you create for a club; the others are managed by their club leads.">
      <EventsWorkspace title="All events" showClub createLabel="Create event" createTitle="Create event"
        canManage={(e) => e.club_id == null || e.created_by === user.email} readOnlyNote="Managed by the club"
        docTypes={DEAN_EVENT_DOCUMENT_TYPES} docDefaultType={defaultEventDocumentType}
        docNote="Attendance sheets, photos, reports or other files. Signed point lists go through the OCR pipeline: uploading here never starts OCR or awards points."
        emptyText="No events yet." />
    </Page>
  );
}
