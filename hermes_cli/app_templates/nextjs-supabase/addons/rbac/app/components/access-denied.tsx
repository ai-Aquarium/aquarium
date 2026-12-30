import Link from "next/link";

export default function AccessDenied({ required }: { required: string }) {
  return (
    <main
      data-component="AccessDenied"
      style={{ padding: "3rem 1.5rem", maxWidth: 640, margin: "0 auto", textAlign: "center" }}
    >
      <div style={{ background: "#fff", borderRadius: 8, padding: "2rem", border: "1px solid #e2e8f0" }}>
        <h1 style={{ fontSize: 20, marginBottom: "0.75rem", color: "#991b1b" }}>Access Denied</h1>
        <p style={{ color: "#475569", marginBottom: "1rem", fontSize: 14 }}>
          Your account does not hold the required permission: <code>{required}</code>.
        </p>
        <Link href="/" style={{ color: "#1d4ed8", textDecoration: "underline", fontSize: 14 }}>
          Return Home
        </Link>
      </div>
    </main>
  );
}
