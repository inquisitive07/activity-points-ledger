import { DEAN_EVENT_DOCUMENT_TYPES, defaultEventDocumentType } from '../api/documents.js';
import { Page } from '../components/ui.jsx';
import { EventsWorkspace } from '../components/Events.jsx';

/**
 * All events. The Dean manages non-club events (club_id NULL); club events are read-only here because the backend
 * lets only the organising club's lead change them.
 */
export default function DeanEvents() {
  return (
    <Page title="Events" sub="Every club and non-club event. You manage non-club activities; club events are managed by their club leads.">
      <EventsWorkspace title="All events" showClub createLabel="Create non-club event" createTitle="Create non-club event"
        canManage={(e) => e.club_id == null} readOnlyNote="Managed by the club"
        docTypes={DEAN_EVENT_DOCUMENT_TYPES} docDefaultType={defaultEventDocumentType}
        docNote="Attendance sheets, photos, reports or other files. Signed point lists go through the OCR pipeline: uploading here never starts OCR or awards points."
        emptyText="No events yet." />
    </Page>
  );
}
