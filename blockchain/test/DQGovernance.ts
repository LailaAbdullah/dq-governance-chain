import { expect } from "chai";
import { network } from "hardhat";

const { ethers } = await network.create();

// Helpers ------------------------------------------------------------
const h = (text: string) => ethers.keccak256(ethers.toUtf8Bytes(text)); // stand-in for an off-chain SHA-256
const DATASET = h("customers_v1");
const DATA_HASH = h("dataset file bytes");
const REPORT_HASH = h("report v1");

async function deployWithRoles() {
  const [admin, executive, analyst, steward, compliance, outsider] = await ethers.getSigners();
  const dq = await ethers.deployContract("DQGovernance");

  const EXECUTIVE = await dq.EXECUTIVE_ROLE();
  const ANALYST = await dq.ANALYST_ROLE();
  const STEWARD = await dq.STEWARD_ROLE();
  const COMPLIANCE = await dq.COMPLIANCE_ROLE();

  await dq.grantRole(EXECUTIVE, executive.address);
  await dq.grantRole(ANALYST, analyst.address);
  await dq.grantRole(STEWARD, steward.address);
  await dq.grantRole(COMPLIANCE, compliance.address);

  return { dq, admin, executive, analyst, steward, compliance, outsider, EXECUTIVE, ANALYST, STEWARD, COMPLIANCE };
}

async function deployWithAssessment() {
  const ctx = await deployWithRoles();
  await ctx.dq.connect(ctx.executive).registerDataset(DATASET, DATA_HASH);
  await ctx.dq.connect(ctx.analyst).submitAssessment(DATASET, REPORT_HASH, 94);
  return ctx; // assessment id 0
}

describe("DQGovernance", function () {
  it("runs the full NDMO workflow: register, assess, issue, resolve, approve, verify", async function () {
    const { dq, executive, analyst, steward, EXECUTIVE, STEWARD } = await deployWithRoles();

    await expect(dq.connect(executive).registerDataset(DATASET, DATA_HASH))
      .to.emit(dq, "DatasetRegistered").withArgs(DATASET, DATA_HASH, executive.address);

    await expect(dq.connect(analyst).submitAssessment(DATASET, REPORT_HASH, 94))
      .to.emit(dq, "AssessmentSubmitted").withArgs(0n, DATASET, REPORT_HASH, 94, analyst.address);

    await expect(dq.connect(analyst).raiseIssue(0, h("5% missing emails")))
      .to.emit(dq, "IssueRaised");

    await expect(dq.connect(steward).resolveIssue(0, h("remediation record")))
      .to.emit(dq, "IssueResolved");

    await expect(dq.connect(executive).approveAssessment(0, EXECUTIVE))
      .to.emit(dq, "AssessmentApproved").withArgs(0n, executive.address, EXECUTIVE);
    expect((await dq.assessments(0)).approved).to.equal(false); // one approval is not enough

    await expect(dq.connect(steward).approveAssessment(0, STEWARD))
      .to.emit(dq, "AssessmentFinalized").withArgs(0n);
    expect((await dq.assessments(0)).approved).to.equal(true);

    expect(await dq.verifyReport(0, REPORT_HASH)).to.equal(true);
  });

  describe("Access control (roles)", function () {
    it("only a Data Quality Analyst can submit an assessment", async function () {
      const { dq, executive, outsider } = await deployWithRoles();
      await dq.connect(executive).registerDataset(DATASET, DATA_HASH);
      await expect(dq.connect(outsider).submitAssessment(DATASET, REPORT_HASH, 90))
        .to.be.revertedWithCustomError(dq, "AccessControlUnauthorizedAccount");
    });

    it("only a Business Data Executive can register a dataset", async function () {
      const { dq, analyst } = await deployWithRoles();
      await expect(dq.connect(analyst).registerDataset(DATASET, DATA_HASH))
        .to.be.revertedWithCustomError(dq, "AccessControlUnauthorizedAccount");
    });

    it("only a Business Data Steward can resolve an issue", async function () {
      const { dq, analyst, executive } = await deployWithAssessment();
      await dq.connect(analyst).raiseIssue(0, h("issue"));
      await expect(dq.connect(executive).resolveIssue(0, h("fix")))
        .to.be.revertedWithCustomError(dq, "AccessControlUnauthorizedAccount");
    });
  });

  describe("R1 - separation of duties and audit independence", function () {
    it("the assessor cannot approve their own assessment", async function () {
      const { dq, analyst, STEWARD } = await deployWithAssessment();
      await dq.grantRole(STEWARD, analyst.address); // same person also holds a steward role
      await expect(dq.connect(analyst).approveAssessment(0, STEWARD))
        .to.be.revertedWith("assessor cannot approve own work");
    });

    it("the Compliance Officer cannot approve, even if given an approver role", async function () {
      const { dq, compliance, EXECUTIVE } = await deployWithAssessment();
      await dq.grantRole(EXECUTIVE, compliance.address);
      await expect(dq.connect(compliance).approveAssessment(0, EXECUTIVE))
        .to.be.revertedWith("compliance officer cannot approve");
    });

    it("the Compliance Officer can still verify any report", async function () {
      const { dq, compliance } = await deployWithAssessment();
      expect(await dq.connect(compliance).verifyReport(0, REPORT_HASH)).to.equal(true);
    });
  });

  describe("R2 - issues must be resolved before approval", function () {
    it("an assessment with an open issue cannot be approved", async function () {
      const { dq, analyst, executive, EXECUTIVE } = await deployWithAssessment();
      await dq.connect(analyst).raiseIssue(0, h("duplicates found"));
      await expect(dq.connect(executive).approveAssessment(0, EXECUTIVE))
        .to.be.revertedWith("open issues");
    });
  });

  describe("R3 - approval by both the Executive and the Steward", function () {
    it("the same account cannot approve twice using two roles", async function () {
      const { dq, executive, EXECUTIVE, STEWARD } = await deployWithAssessment();
      await dq.grantRole(STEWARD, executive.address);
      await dq.connect(executive).approveAssessment(0, EXECUTIVE);
      await expect(dq.connect(executive).approveAssessment(0, STEWARD))
        .to.be.revertedWith("account already approved");
    });

    it("two executives cannot replace the steward's approval", async function () {
      const { dq, executive, outsider, EXECUTIVE } = await deployWithAssessment();
      await dq.grantRole(EXECUTIVE, outsider.address);
      await dq.connect(executive).approveAssessment(0, EXECUTIVE);
      await expect(dq.connect(outsider).approveAssessment(0, EXECUTIVE))
        .to.be.revertedWith("executive already approved");
    });

    it("the analyst role cannot be used to approve", async function () {
      const { dq, executive, ANALYST } = await deployWithAssessment();
      await dq.grantRole(ANALYST, executive.address);
      await expect(dq.connect(executive).approveAssessment(0, ANALYST))
        .to.be.revertedWith("role cannot approve");
    });
  });

  describe("R4 - append-only records", function () {
    it("exposes no function that updates or deletes a record", async function () {
      const { dq } = await deployWithRoles();
      const names = dq.interface.fragments
        .filter((f) => f.type === "function")
        .map((f) => (f as any).name.toLowerCase());
      for (const word of ["update", "delete", "remove", "edit", "set"]) {
        expect(names.some((n: string) => n.startsWith(word))).to.equal(false);
      }
    });
  });

  describe("Verification (tamper detection)", function () {
    it("detects a modified report: a different hash does not match", async function () {
      const { dq } = await deployWithAssessment();
      expect(await dq.verifyReport(0, h("report v1 - score changed to 99"))).to.equal(false);
    });

    it("detects a modified dataset", async function () {
      const { dq } = await deployWithAssessment();
      expect(await dq.verifyDataset(DATASET, h("tampered dataset"))).to.equal(false);
    });
  });
});
