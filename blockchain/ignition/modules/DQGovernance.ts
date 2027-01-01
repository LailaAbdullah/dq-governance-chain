import { buildModule } from "@nomicfoundation/hardhat-ignition/modules";

// Deploys DQGovernance and grants the four NDMO roles to test accounts 1-4
// of the local Hardhat network (account 0 is the deployer/admin).
export default buildModule("DQGovernanceModule", (m) => {
  const dq = m.contract("DQGovernance");

  const executive = m.getAccount(1);  // Business Data Executive
  const analyst = m.getAccount(2);    // Data Quality Analyst
  const steward = m.getAccount(3);    // Business Data Steward
  const compliance = m.getAccount(4); // Compliance Officer

  const EXECUTIVE = m.staticCall(dq, "EXECUTIVE_ROLE", [], 0, { id: "executiveRole" });
  const ANALYST = m.staticCall(dq, "ANALYST_ROLE", [], 0, { id: "analystRole" });
  const STEWARD = m.staticCall(dq, "STEWARD_ROLE", [], 0, { id: "stewardRole" });
  const COMPLIANCE = m.staticCall(dq, "COMPLIANCE_ROLE", [], 0, { id: "complianceRole" });

  m.call(dq, "grantRole", [EXECUTIVE, executive], { id: "grantExecutive" });
  m.call(dq, "grantRole", [ANALYST, analyst], { id: "grantAnalyst" });
  m.call(dq, "grantRole", [STEWARD, steward], { id: "grantSteward" });
  m.call(dq, "grantRole", [COMPLIANCE, compliance], { id: "grantCompliance" });

  return { dq };
});
