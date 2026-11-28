import { AuditWorkspace } from "@/components/audit-workspace";

export default async function DocumentAuditPage({ params }: { params: Promise<{ id: string }> }) {
  const { id } = await params;
  return <AuditWorkspace documentId={id} />;
}

