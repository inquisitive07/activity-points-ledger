import { LayoutDashboard, CalendarDays, Users, CalendarCog, FilePlus2, FolderLock, CalendarPlus, ClipboardCheck, ScanSearch, Inbox, Building2, KeyRound, ScrollText, GraduationCap } from 'lucide-react';

/** Keys are the backend roles (USER_ACCOUNT.role). Each entry: [path, label, icon]. */
export const NAV = {
  STUDENT: [['/student', 'Dashboard', LayoutDashboard], ['/student/events', 'Events', CalendarDays], ['/student/claims', 'Claims & evidence', FilePlus2], ['/student/vault', 'Document vault', FolderLock]],
  CLUB_LEAD: [['/club', 'Dashboard', LayoutDashboard], ['/club/events', 'Events', CalendarPlus], ['/club/queue', 'Verification queue', ClipboardCheck]],
  DEAN: [['/dean', 'Overview', LayoutDashboard], ['/dean/ocr', 'OCR pipeline', ScanSearch], ['/dean/claims', 'Claim approvals', Inbox], ['/dean/students', 'Students', Users], ['/dean/events', 'Events', CalendarCog], ['/dean/clubs', 'Club accountability', Building2], ['/dean/accounts', 'Accounts', KeyRound], ['/dean/audit', 'Audit & reports', ScrollText]],
  HOD: [['/hod', 'Department', GraduationCap]],
};
export const HOME = { STUDENT: '/student', CLUB_LEAD: '/club', DEAN: '/dean', HOD: '/hod' };
