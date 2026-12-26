/**
 * Dean OCR pipeline: signed-list upload -> OCR batch (polled) -> record review -> confirm -> commit to the ledger.
 * Rules live in vtu-backend/app/services/ocr.py; this screen never decides what may be awarded, it explains it and
 * shows the backend's answer. OCR and confirmation only stage records: only the commit writes POINT_LEDGER.
 *
 * Batch:  QUEUED -> PROCESSING -> REVIEW | FAILED;  REVIEW -> COMMITTED | DISCARDED.  FAILED -> retry (new batch).
 *         QUEUED/PROCESSING stuck past OCR_STALE_MINUTES -> mark-failed -> FAILED -> retry.
 * Record: VALID | EXCEPTION -> confirm -> CONFIRMED;   -> reject (dismiss) -> DISMISSED;  -> correct -> re-validated.
 *         CONFIRMED | DISMISSED -> reopen -> re-validated (VALID | EXCEPTION). Only while the batch is in REVIEW.
 */
import { useState } from 'react';
import { useSearchParams } from 'react-router-dom';
import { BatchDetail } from '../components/ocr/BatchDetail.jsx';
import { BatchList } from '../components/ocr/Batches.jsx';
import { SignedListUpload } from '../components/ocr/Upload.jsx';
import { Notice, Page } from '../components/ui.jsx';

export default function DeanOcr() {
  const [params, setParams] = useSearchParams();
  const selected = params.get('batch') ? Number(params.get('batch')) : null;
  const [listKey, setListKey] = useState(0);
  const open = (id) => setParams(id ? { batch: String(id) } : {}, { replace: true });
  const refreshList = () => setListKey((k) => k + 1);

  return (
    <Page title="OCR pipeline" sub="OCR reads a signed list, the student registry validates it, you review every record, and one transaction commits the awards.">
      <Notice tone="brand" title="Confirming a record is not awarding points">
        OCR output and confirmed records are staged only. Points are written to the official ledger when you commit a batch, all records together or none.
      </Notice>
      <SignedListUpload onStarted={(b) => { refreshList(); open(b.ocr_batch_id); }} />
      <BatchList selectedId={selected} onOpen={open} reloadKey={listKey} />
      {selected && <BatchDetail key={selected} batchId={selected} onChanged={refreshList} onOpen={open} />}
    </Page>
  );
}
