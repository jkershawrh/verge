Feature: Revocation enforcement
  A revoked capability must be impossible to execute (AGENTS.md safety invariant).

  Scenario: A revoked capability cannot execute
    Given a registry with an authorized capability for "data.list.reverse_words"
    When the capability is revoked with reason "drift simulation"
    And a task of that family is submitted
    Then the engine does not execute the revoked capability
    And the task is resolved through the generative lane
    And the revocation is recorded in the promotion ledger
    And a later authorization attempt on the revoked capability is refused

  Scenario: A tampered manifest is detected
    Given a registry with an authorized capability for "data.string.normalize_email_list"
    When the capability is revoked with reason "pre-tamper revocation"
    And the capability manifest file is tampered with
    Then the tampered projection is detected against the ledger
    And the capability is not served as authorized by the ledger-authoritative check
