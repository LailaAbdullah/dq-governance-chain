// SPDX-License-Identifier: MIT
pragma solidity ^0.8.28;

import "@openzeppelin/contracts/access/AccessControl.sol";

/// @title DQGovernance
/// @notice Tamper-evident data quality (DQ) governance records, aligned with the
///         Saudi NDMO Data Management and Personal Data Protection Standards.
/// @dev    Roles follow NDMO control DG.4, the issue workflow follows DQ.2.2 and
///         DQ.2.3, and audit independence follows DG.4.6 / DG.5.
///         Datasets and full reports stay off-chain; only their SHA-256 hashes
///         are stored here (Off-chain Data Storage pattern).
///         The contract is append-only: it has no function that updates or
///         deletes a record (rule R4).
contract DQGovernance is AccessControl {
    // ------------------------------------------------------------------
    // Roles (NDMO names)
    // ------------------------------------------------------------------
    bytes32 public constant EXECUTIVE_ROLE  = keccak256("BUSINESS_DATA_EXECUTIVE"); // DG.4.8 (data owner)
    bytes32 public constant ANALYST_ROLE    = keccak256("DATA_QUALITY_ANALYST");    // DQ.2.1
    bytes32 public constant STEWARD_ROLE    = keccak256("BUSINESS_DATA_STEWARD");   // DG.4.9
    bytes32 public constant COMPLIANCE_ROLE = keccak256("COMPLIANCE_OFFICER");      // DG.4.6 (auditor)

    // ------------------------------------------------------------------
    // Data structures
    // ------------------------------------------------------------------
    struct Dataset {
        bytes32 dataHash;      // SHA-256 of the dataset file
        address executive;     // Business Data Executive who registered it
        uint64  registeredAt;  // block timestamp
        bool    exists;
    }

    struct Assessment {
        bytes32 datasetId;
        bytes32 reportHash;    // SHA-256 of the full off-chain DQ report (JSON)
        uint8   score;         // overall DQ score, 0-100
        address assessor;      // Data Quality Analyst
        uint64  submittedAt;   // block timestamp
        uint16  openIssues;
        bool    executiveApproved;
        bool    stewardApproved;
        bool    approved;      // true once both approvals are recorded
    }

    struct Issue {
        uint256 assessmentId;
        bytes32 descriptionHash; // hash of the issue description (off-chain)
        address raisedBy;        // Data Quality Analyst
        uint64  raisedAt;
        bool    resolved;
        bytes32 remediationHash; // hash of the DQ.2.3 remediation record
        address resolvedBy;      // Business Data Steward
        uint64  resolvedAt;
    }

    mapping(bytes32 => Dataset) public datasets;
    Assessment[] public assessments;
    Issue[] public issues;
    mapping(uint256 => mapping(address => bool)) public approvedByAccount;

    // ------------------------------------------------------------------
    // Events (together they form the audit trail)
    // ------------------------------------------------------------------
    event DatasetRegistered(bytes32 indexed datasetId, bytes32 dataHash, address indexed executive);
    event AssessmentSubmitted(uint256 indexed assessmentId, bytes32 indexed datasetId, bytes32 reportHash, uint8 score, address indexed assessor);
    event IssueRaised(uint256 indexed issueId, uint256 indexed assessmentId, bytes32 descriptionHash, address indexed raisedBy);
    event IssueResolved(uint256 indexed issueId, uint256 indexed assessmentId, bytes32 remediationHash, address indexed resolvedBy);
    event AssessmentApproved(uint256 indexed assessmentId, address indexed approver, bytes32 role);
    event AssessmentFinalized(uint256 indexed assessmentId);

    constructor() {
        // The deployer only distributes roles. In a real consortium, role
        // assignment would itself require multi-party approval (a stated limitation).
        _grantRole(DEFAULT_ADMIN_ROLE, msg.sender);
    }

    // ------------------------------------------------------------------
    // Step 1 - Business Data Executive registers a dataset
    // ------------------------------------------------------------------
    function registerDataset(bytes32 datasetId, bytes32 dataHash) external onlyRole(EXECUTIVE_ROLE) {
        require(!datasets[datasetId].exists, "dataset already registered");
        datasets[datasetId] = Dataset(dataHash, msg.sender, uint64(block.timestamp), true);
        emit DatasetRegistered(datasetId, dataHash, msg.sender);
    }

    // ------------------------------------------------------------------
    // Step 2 - Data Quality Analyst submits an assessment (DQ.2.1)
    // A correction is always a NEW assessment (rule R4).
    // ------------------------------------------------------------------
    function submitAssessment(bytes32 datasetId, bytes32 reportHash, uint8 score)
        external
        onlyRole(ANALYST_ROLE)
        returns (uint256 assessmentId)
    {
        require(datasets[datasetId].exists, "unknown dataset");
        require(score <= 100, "score must be 0-100");
        assessmentId = assessments.length;
        assessments.push(Assessment({
            datasetId: datasetId,
            reportHash: reportHash,
            score: score,
            assessor: msg.sender,
            submittedAt: uint64(block.timestamp),
            openIssues: 0,
            executiveApproved: false,
            stewardApproved: false,
            approved: false
        }));
        emit AssessmentSubmitted(assessmentId, datasetId, reportHash, score, msg.sender);
    }

    // ------------------------------------------------------------------
    // Step 3 - Data Quality Analyst raises an issue (reported per DQ.2.2)
    // ------------------------------------------------------------------
    function raiseIssue(uint256 assessmentId, bytes32 descriptionHash)
        external
        onlyRole(ANALYST_ROLE)
        returns (uint256 issueId)
    {
        require(assessmentId < assessments.length, "unknown assessment");
        Assessment storage a = assessments[assessmentId];
        require(!a.approved, "assessment already approved");
        issueId = issues.length;
        issues.push(Issue({
            assessmentId: assessmentId,
            descriptionHash: descriptionHash,
            raisedBy: msg.sender,
            raisedAt: uint64(block.timestamp),
            resolved: false,
            remediationHash: bytes32(0),
            resolvedBy: address(0),
            resolvedAt: 0
        }));
        a.openIssues += 1;
        emit IssueRaised(issueId, assessmentId, descriptionHash, msg.sender);
    }

    // ------------------------------------------------------------------
    // Step 4 - Business Data Steward resolves an issue (DQ.2.3)
    // ------------------------------------------------------------------
    function resolveIssue(uint256 issueId, bytes32 remediationHash) external onlyRole(STEWARD_ROLE) {
        require(issueId < issues.length, "unknown issue");
        Issue storage i = issues[issueId];
        require(!i.resolved, "issue already resolved");
        require(remediationHash != bytes32(0), "remediation record required");
        i.resolved = true;
        i.remediationHash = remediationHash;
        i.resolvedBy = msg.sender;
        i.resolvedAt = uint64(block.timestamp);
        assessments[i.assessmentId].openIssues -= 1;
        emit IssueResolved(issueId, i.assessmentId, remediationHash, msg.sender);
    }

    // ------------------------------------------------------------------
    // Steps 5-6 - Approval by the Business Data Executive AND the Business
    // Data Steward. Rules R1, R2 and R3 are enforced here.
    // ------------------------------------------------------------------
    function approveAssessment(uint256 assessmentId, bytes32 role) external onlyRole(role) {
        require(role == EXECUTIVE_ROLE || role == STEWARD_ROLE, "role cannot approve");
        require(assessmentId < assessments.length, "unknown assessment");
        Assessment storage a = assessments[assessmentId];

        // R1 - separation of duties and audit independence (DG.4.6)
        require(msg.sender != a.assessor, "assessor cannot approve own work");
        require(!hasRole(COMPLIANCE_ROLE, msg.sender), "compliance officer cannot approve");
        // R2 - all issues resolved first
        require(a.openIssues == 0, "open issues");
        // R3 - one approval per role, from two distinct accounts
        require(!a.approved, "already approved");
        require(!approvedByAccount[assessmentId][msg.sender], "account already approved");
        if (role == EXECUTIVE_ROLE) {
            require(!a.executiveApproved, "executive already approved");
            a.executiveApproved = true;
        } else {
            require(!a.stewardApproved, "steward already approved");
            a.stewardApproved = true;
        }
        approvedByAccount[assessmentId][msg.sender] = true;
        emit AssessmentApproved(assessmentId, msg.sender, role);

        if (a.executiveApproved && a.stewardApproved) {
            a.approved = true;
            emit AssessmentFinalized(assessmentId);
        }
    }

    // ------------------------------------------------------------------
    // Step 7 - Verification by anyone, e.g. the Compliance Officer (DG.5)
    // ------------------------------------------------------------------
    function verifyReport(uint256 assessmentId, bytes32 reportHash) external view returns (bool) {
        require(assessmentId < assessments.length, "unknown assessment");
        return assessments[assessmentId].reportHash == reportHash;
    }

    function verifyDataset(bytes32 datasetId, bytes32 dataHash) external view returns (bool) {
        require(datasets[datasetId].exists, "unknown dataset");
        return datasets[datasetId].dataHash == dataHash;
    }

    function assessmentCount() external view returns (uint256) { return assessments.length; }
    function issueCount() external view returns (uint256) { return issues.length; }
}
