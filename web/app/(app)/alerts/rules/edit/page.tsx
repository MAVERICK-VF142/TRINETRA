"use client";

import Link from "next/link";
import { useSearchParams } from "next/navigation";
import { RuleForm } from "@/components/rule-form";
import { Loaded, Page } from "@/components/ui";
import { type Camera, type Rule, useApi } from "@/lib/api";

export default function EditRule() {
  const id = useSearchParams().get("id");
  const rule = useApi<Rule>(id && `/rules/${id}`);
  const camera = useApi<Camera>(rule.data ? `/cameras/${rule.data.camera_id}` : null, 5000);
  return (
    <Page title={rule.data ? `Edit ${rule.data.name}` : "Edit rule"} back={{ href: "/alerts/rules/", label: "alert rules" }}>
      <Loaded from={{ data: rule.data && camera.data && { r: rule.data, c: camera.data }, error: rule.error ?? camera.error }}>
        {({ r, c }) => (
          <>
            <RuleForm camera={c} rule={r} />
            <p className="apart"><Link href={`/alerts/rules/delete/?id=${id}`}>Delete this rule</Link></p>
          </>
        )}
      </Loaded>
    </Page>
  );
}
